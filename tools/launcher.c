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
 * Exit statuses: the child's own status when it runs; 126 when the
 * launcher cannot set itself up; 127 when the interpreter cannot be
 * spawned; 128 + signal when the child dies by signal.
 */

#include <errno.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <spawn.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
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
