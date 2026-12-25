/* DeskPilot's bundle launcher: the executable inside DeskPilot.app.
 *
 * The launcher exists so the bundle has an executable of its own.
 * macOS attributes the Accessibility permission to a process's
 * responsible process, so the grant must be requested by a process
 * whose responsible process is this bundle — not by a terminal or a
 * bare interpreter. The launcher therefore stays a thin native shim:
 * it records the bundle identity in the environment and *spawns* —
 * never execs, so the child keeps this bundle as its responsible
 * process — the project's virtualenv interpreter running
 * deskpilot.app_host, then waits and forwards the child's exit
 * status.
 *
 * The Accessibility request comes first, unconditionally. Since the
 * Stage 2.6 diagnosis iteration, the launcher makes the request
 * itself, before spawning: the requesting process is then
 * unambiguously this bundle's own executable, not the Python child
 * — whose process image is Homebrew's Python.app, an identity TCC
 * might attribute the request to instead. And since Stage 2.8 the
 * request precedes *everything*, including project-root resolution:
 * Stage 2.7's launcher derived the root first and exited 126 when
 * the bundle sat anywhere unexpected, so the /Applications copy
 * never asked at all and the install-location test was vacuous.
 * Wherever the bundle lives, it asks, and it logs. The launcher
 * appends one JSON line (stage "launcher") to
 * ~/Library/Logs/DeskPilot/host_status.jsonl; the Python host
 * appends its own line (stage "host") from its own check, so the
 * two identities can be compared. The log lives outside the project
 * checkout on purpose: the checkout sits in a SynologyDrive folder,
 * and that folder's file-access TCC prompt gated the old in-project
 * log write, which made a Stage 2.5 launch look blocked on the
 * Accessibility request when it was actually blocked on the log.
 *
 * The project root — needed only to find the interpreter — is
 * resolved, in order: the DESKPILOT_PROJECT_ROOT environment
 * variable; Contents/Resources/project_root.txt inside this bundle
 * (written by tools/build_app.sh), which is how an installed copy
 * (e.g. in /Applications) finds its project without living inside
 * a dev folder; and, as a last resort, the legacy derivation that
 * assumes the bundle sits at <root>/app/DeskPilot.app. When none
 * of the three resolves, the launcher exits 126 — after the
 * request and the log line, never before.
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

/* Read the first line of `path` into `out`, trimmed of trailing
 * whitespace. Returns false when the file cannot be read or the
 * line is empty. */
static bool read_first_line(const char *path, char *out, size_t out_size) {
    FILE *handle = fopen(path, "r");
    if (handle == NULL) {
        return false;
    }
    char *line = fgets(out, (int)out_size, handle);
    fclose(handle);
    if (line == NULL) {
        return false;
    }
    size_t len = strlen(out);
    while (len > 0 && (out[len - 1] == '\n' || out[len - 1] == '\r' ||
                       out[len - 1] == ' ' || out[len - 1] == '\t')) {
        out[--len] = '\0';
    }
    return len > 0;
}

/* Resolve the project root, in order:
 *
 * 1. DESKPILOT_PROJECT_ROOT, when set and non-empty — an explicit
 *    override always wins.
 * 2. Contents/Resources/project_root.txt inside this bundle,
 *    written by tools/build_app.sh at build time — an installed
 *    copy (e.g. in /Applications) finds its project this way and
 *    never has to live inside a dev folder.
 * 3. The legacy derivation: the bundle at <root>/app/DeskPilot.app,
 *    five components up from the executable.
 *
 * Returns false when none of the three resolves. */
static bool resolve_project_root(const char *exe_path, char *out,
                                 size_t out_size) {
    const char *env_root = getenv("DESKPILOT_PROJECT_ROOT");
    if (env_root != NULL && env_root[0] != '\0') {
        snprintf(out, out_size, "%s", env_root);
        return true;
    }

    /* exe_path is <bundle>/Contents/MacOS/DeskPilot; stripping two
     * components (the file, MacOS) leaves the Contents directory. */
    char contents[PATH_MAX];
    snprintf(contents, sizeof(contents), "%s", exe_path);
    if (strip_component(contents) && strip_component(contents)) {
        char config[PATH_MAX];
        snprintf(config, sizeof(config), "%s/Resources/project_root.txt",
                 contents);
        if (read_first_line(config, out, out_size)) {
            return true;
        }
    }

    char legacy[PATH_MAX];
    snprintf(legacy, sizeof(legacy), "%s", exe_path);
    for (int i = 0; i < 5; i++) {
        if (!strip_component(legacy)) {
            return false;
        }
    }
    snprintf(out, out_size, "%s", legacy);
    return true;
}

int main(int argc, char **argv) {
    /* The bundle's own request, made by the bundle's own executable
     * before anything else exists — and before anything else can
     * fail. Wherever the bundle lives, it asks, and it logs. */
    double ax_elapsed_ms = 0.0;
    bool launcher_trusted = request_trust(&ax_elapsed_ms);
    record_launcher_status(launcher_trusted, ax_elapsed_ms);

    char exe_path[PATH_MAX];
    uint32_t size = sizeof(exe_path);
    if (_NSGetExecutablePath(exe_path, &size) != 0) {
        fprintf(stderr, "DeskPilot: cannot resolve the executable path\n");
        return 126;
    }

    char root[PATH_MAX];
    if (!resolve_project_root(exe_path, root, sizeof(root))) {
        fprintf(stderr,
                "DeskPilot: cannot determine the project root: "
                "DESKPILOT_PROJECT_ROOT is unset, the bundle carries no "
                "Contents/Resources/project_root.txt, and it does not "
                "sit at <root>/app/DeskPilot.app\n");
        return 126;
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
