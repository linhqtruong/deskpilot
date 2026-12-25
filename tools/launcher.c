/* DeskPilot's bundle launcher: the executable inside DeskPilot.app.
 *
 * The launcher exists so the bundle has an executable of its own.
 * macOS attributes the Accessibility permission to a process's
 * responsible process, so the grant must be requested by a process
 * whose responsible process is this bundle — not by a terminal or a
 * bare interpreter. The launcher therefore stays a thin native shim:
 * it derives the project root from its own path (the bundle lives at
 * <root>/app/DeskPilot.app), records the bundle identity in the
 * environment, and *spawns* — never execs, so the child keeps this
 * bundle as its responsible process — the project's virtualenv
 * interpreter running deskpilot.app_host, then waits and forwards
 * the child's exit status.
 *
 * Since the Stage 2.6 diagnosis iteration, the launcher also makes
 * the Accessibility request itself, before spawning: the requesting
 * process is then unambiguously this bundle's own executable, not
 * the Python child — whose process image is Homebrew's Python.app,
 * an identity TCC might attribute the request to instead. The
 * launcher appends one JSON line (stage "launcher") to
 * ~/Library/Logs/DeskPilot/host_status.jsonl; the Python host
 * appends its own line (stage "host") from its own check, so the
 * two identities can be compared. The log lives outside the project
 * checkout on purpose: the checkout sits in a SynologyDrive folder,
 * and that folder's file-access TCC prompt gated the old in-project
 * log write, which made a Stage 2.5 launch look blocked on the
 * Accessibility request when it was actually blocked on the log.
 *
 * Exit statuses: the child's own status when it runs; 126 when the
 * launcher cannot set itself up; 127 when the interpreter cannot be
 * spawned; 128 + signal when the child dies by signal.
 */

#include <ApplicationServices/ApplicationServices.h>
#include <CoreFoundation/CoreFoundation.h>
#include <errno.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <spawn.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

extern char **environ;

#define DESKPILOT_BUNDLE_ID "com.linhtruong.deskpilot"

/* Truncate the last path component of `path` in place. */
static bool strip_component(char *path) {
    char *slash = strrchr(path, '/');
    if (slash == NULL || slash == path) {
        return false;
    }
    *slash = '\0';
    return true;
}

/* Ask the system, with the prompt option set, whether this process
 * holds the Accessibility permission; report how long the call took
 * (a call that blocks is evidence a dialog was presented). */
static bool request_trust(double *elapsed_ms) {
    const void *keys[] = {kAXTrustedCheckOptionPrompt};
    const void *values[] = {kCFBooleanTrue};
    CFDictionaryRef options =
        CFDictionaryCreate(kCFAllocatorDefault, keys, values, 1,
                           &kCFTypeDictionaryKeyCallBacks,
                           &kCFTypeDictionaryValueCallBacks);
    struct timespec start, end;
    clock_gettime(CLOCK_MONOTONIC, &start);
    bool trusted = AXIsProcessTrustedWithOptions(options);
    clock_gettime(CLOCK_MONOTONIC, &end);
    if (options != NULL) {
        CFRelease(options);
    }
    *elapsed_ms = (double)(end.tv_sec - start.tv_sec) * 1000.0 +
                  (double)(end.tv_nsec - start.tv_nsec) / 1000000.0;
    return trusted;
}

/* Append this launcher's status line to
 * ~/Library/Logs/DeskPilot/host_status.jsonl. Best-effort: a logging
 * failure must never stop the launch. */
static void record_launcher_status(bool trusted, double elapsed_ms) {
    const char *home = getenv("HOME");
    if (home == NULL) {
        return;
    }
    char dir[PATH_MAX];
    char path[PATH_MAX];
    snprintf(dir, sizeof(dir), "%s/Library/Logs/DeskPilot", home);
    mkdir(dir, 0755); /* the parents exist; EEXIST is fine */
    snprintf(path, sizeof(path), "%s/host_status.jsonl", dir);
    FILE *handle = fopen(path, "a");
    if (handle == NULL) {
        return;
    }
    char timestamp[64];
    time_t now = time(NULL);
    struct tm utc;
    gmtime_r(&now, &utc);
    strftime(timestamp, sizeof(timestamp), "%Y-%m-%dT%H:%M:%S+00:00", &utc);
    fprintf(handle,
            "{\"timestamp\": \"%s\", \"trusted\": %s, \"pid\": %d, "
            "\"bundle_id\": \"%s\", \"stage\": \"launcher\", "
            "\"elapsed_ms\": %.1f}\n",
            timestamp, trusted ? "true" : "false", (int)getpid(),
            DESKPILOT_BUNDLE_ID, elapsed_ms);
    fclose(handle);
}

int main(int argc, char **argv) {
    char exe_path[PATH_MAX];
    uint32_t size = sizeof(exe_path);
    if (_NSGetExecutablePath(exe_path, &size) != 0) {
        fprintf(stderr, "DeskPilot: cannot resolve the executable path\n");
        return 126;
    }

    /* exe_path is <root>/app/DeskPilot.app/Contents/MacOS/DeskPilot;
     * stripping five components (the file, MacOS, Contents,
     * DeskPilot.app, app) leaves the project root. */
    char root[PATH_MAX];
    snprintf(root, sizeof(root), "%s", exe_path);
    for (int i = 0; i < 5; i++) {
        if (!strip_component(root)) {
            fprintf(stderr, "DeskPilot: unexpected bundle location: %s\n", exe_path);
            return 126;
        }
    }

    char python[PATH_MAX];
    snprintf(python, sizeof(python), "%s/.venv/bin/python", root);
    if (access(python, X_OK) != 0) {
        fprintf(stderr, "DeskPilot: no interpreter at %s (run `make setup`)\n", python);
        return 127;
    }

    setenv("DESKPILOT_BUNDLE_ID", DESKPILOT_BUNDLE_ID, 1);
    setenv("DESKPILOT_PROJECT_ROOT", root, 1);
    if (chdir(root) != 0) {
        perror("DeskPilot: chdir to the project root");
        return 126;
    }

    /* The bundle's own request, made by the bundle's own executable
     * before any child exists. */
    double ax_elapsed_ms = 0.0;
    bool launcher_trusted = request_trust(&ax_elapsed_ms);
    record_launcher_status(launcher_trusted, ax_elapsed_ms);

    char **child_argv = calloc((size_t)argc + 3, sizeof(char *));
    if (child_argv == NULL) {
        fprintf(stderr, "DeskPilot: out of memory\n");
        return 126;
    }
    child_argv[0] = python;
    child_argv[1] = "-m";
    child_argv[2] = "deskpilot.app_host";
    for (int i = 1; i < argc; i++) {
        child_argv[2 + i] = argv[i];
    }
    child_argv[argc + 2] = NULL;

    pid_t pid;
    int spawn_rc = posix_spawn(&pid, python, NULL, NULL, child_argv, environ);
    if (spawn_rc != 0) {
        fprintf(stderr, "DeskPilot: posix_spawn: %s\n", strerror(spawn_rc));
        return 127;
    }

    int status;
    while (waitpid(pid, &status, 0) < 0) {
        if (errno != EINTR) {
            perror("DeskPilot: waitpid");
            return 126;
        }
    }
    if (WIFEXITED(status)) {
        return WEXITSTATUS(status);
    }
    if (WIFSIGNALED(status)) {
        return 128 + WTERMSIG(status);
    }
    return 126;
}
