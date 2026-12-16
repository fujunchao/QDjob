#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <grp.h>
#include <linux/audit.h>
#include <linux/filter.h>
#include <linux/landlock.h>
#include <linux/seccomp.h>
#include <stddef.h>
#include <stdint.h>
#include <sched.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/resource.h>
#include <sys/syscall.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

#if defined(__x86_64__)
#define AUDIT_ARCH_NATIVE AUDIT_ARCH_X86_64
#elif defined(__aarch64__)
#define AUDIT_ARCH_NATIVE AUDIT_ARCH_AARCH64
#else
#error "The TDC sandbox supports Linux amd64 and arm64 only"
#endif

static void die(const char *what) {
    fprintf(stderr, "tdc_sandbox: %s: %s\n", what, strerror(errno));
    _exit(126);
}

#ifndef TDC_SANDBOX_LIBRARY
static void set_limit(int resource, rlim_t value, const char *name) {
    struct rlimit limit = {value, value};
    if (setrlimit(resource, &limit) != 0) die(name);
}
#endif

static int add_path_rule(int ruleset_fd, const char *path, uint64_t access) {
    int fd = open(path, O_PATH | O_CLOEXEC);
    if (fd < 0) {
        if (errno == ENOENT || errno == ENOTDIR) return 0;
        return -1;
    }
    struct landlock_path_beneath_attr path_beneath = {
        .allowed_access = access,
        .parent_fd = fd,
    };
    int result = syscall(__NR_landlock_add_rule, ruleset_fd,
                         LANDLOCK_RULE_PATH_BENEATH, &path_beneath, 0);
    int saved = errno;
    close(fd);
    errno = saved;
    return result;
}

__attribute__((unused)) static void restrict_filesystem(void) {
    int abi = syscall(__NR_landlock_create_ruleset, NULL, 0,
                      LANDLOCK_CREATE_RULESET_VERSION);
    if (abi < 1) die("Landlock ABI v1 or newer is required");

    uint64_t handled_fs = LANDLOCK_ACCESS_FS_EXECUTE |
                          LANDLOCK_ACCESS_FS_WRITE_FILE |
                          LANDLOCK_ACCESS_FS_READ_FILE |
                          LANDLOCK_ACCESS_FS_READ_DIR |
                          LANDLOCK_ACCESS_FS_REMOVE_DIR |
                          LANDLOCK_ACCESS_FS_REMOVE_FILE |
                          LANDLOCK_ACCESS_FS_MAKE_CHAR |
                          LANDLOCK_ACCESS_FS_MAKE_DIR |
                          LANDLOCK_ACCESS_FS_MAKE_REG |
                          LANDLOCK_ACCESS_FS_MAKE_SOCK |
                          LANDLOCK_ACCESS_FS_MAKE_FIFO |
                          LANDLOCK_ACCESS_FS_MAKE_BLOCK |
                          LANDLOCK_ACCESS_FS_MAKE_SYM;
#ifdef LANDLOCK_ACCESS_FS_REFER
    if (abi >= 2) handled_fs |= LANDLOCK_ACCESS_FS_REFER;
#endif
#ifdef LANDLOCK_ACCESS_FS_TRUNCATE
    if (abi >= 3) handled_fs |= LANDLOCK_ACCESS_FS_TRUNCATE;
#endif
#ifdef LANDLOCK_ACCESS_FS_IOCTL_DEV
    if (abi >= 5) handled_fs |= LANDLOCK_ACCESS_FS_IOCTL_DEV;
#endif

    struct landlock_ruleset_attr ruleset_attr = {
        .handled_access_fs = handled_fs,
    };
    int ruleset_fd = syscall(__NR_landlock_create_ruleset, &ruleset_attr,
                             sizeof(ruleset_attr), 0);
    if (ruleset_fd < 0) die("create Landlock ruleset");

    uint64_t read_dirs = LANDLOCK_ACCESS_FS_READ_DIR;
    uint64_t read_files = read_dirs | LANDLOCK_ACCESS_FS_READ_FILE;
    const char *directories[] = {"/usr"};
    for (size_t i = 0; i < sizeof(directories) / sizeof(directories[0]); i++) {
        if (add_path_rule(ruleset_fd, directories[i], read_files) != 0)
            die("add runtime filesystem rule");
    }
    const char *etc_directories[] = {"/etc", "/etc/ssl"};
    for (size_t i = 0; i < sizeof(etc_directories) / sizeof(etc_directories[0]); i++) {
        if (add_path_rule(ruleset_fd, etc_directories[i], read_dirs) != 0)
            die("add required etc directory rule");
    }
    const char *etc_files[] = {
        "/etc/ld.so.cache", "/etc/localtime", "/etc/passwd", "/etc/group",
        "/etc/os-release", "/etc/nsswitch.conf", "/etc/host.conf", "/etc/gai.conf",
        "/etc/ssl/openssl.cnf",
    };
    for (size_t i = 0; i < sizeof(etc_files) / sizeof(etc_files[0]); i++) {
        if (add_path_rule(ruleset_fd, etc_files[i], LANDLOCK_ACCESS_FS_READ_FILE) != 0)
            die("add required etc file rule");
    }
    if (add_path_rule(ruleset_fd, "/dev", read_dirs) != 0)
        die("add /dev directory rule");
    if (add_path_rule(ruleset_fd, "/dev/null", LANDLOCK_ACCESS_FS_READ_FILE) != 0)
        die("add /dev/null rule");
    if (add_path_rule(ruleset_fd, "/dev/urandom", LANDLOCK_ACCESS_FS_READ_FILE) != 0)
        die("add random device rule");
    if (add_path_rule(ruleset_fd, "/proc", read_dirs) != 0)
        die("add proc directory rule");
    if (add_path_rule(ruleset_fd, "/proc/self", read_files) != 0)
        die("add own proc entry rule");

    if (prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0)
        die("set no-new-privileges");
    if (syscall(__NR_landlock_restrict_self, ruleset_fd, 0) != 0)
        die("restrict filesystem");
    close(ruleset_fd);
}

#define DENY_SYSCALL(nr) \
    BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, (nr), 0, 1), \
    BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_ERRNO | (EPERM & SECCOMP_RET_DATA))

__attribute__((unused)) static void restrict_syscalls(void) {
    struct sock_filter filter[] = {
        BPF_STMT(BPF_LD | BPF_W | BPF_ABS, offsetof(struct seccomp_data, arch)),
        BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, AUDIT_ARCH_NATIVE, 1, 0),
        BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_KILL_PROCESS),
        BPF_STMT(BPF_LD | BPF_W | BPF_ABS, offsetof(struct seccomp_data, nr)),
        DENY_SYSCALL(__NR_socket),
        DENY_SYSCALL(__NR_socketpair),
        DENY_SYSCALL(__NR_connect),
        DENY_SYSCALL(__NR_accept),
        DENY_SYSCALL(__NR_accept4),
        DENY_SYSCALL(__NR_bind),
        DENY_SYSCALL(__NR_listen),
        DENY_SYSCALL(__NR_sendto),
        DENY_SYSCALL(__NR_sendmsg),
        DENY_SYSCALL(__NR_recvfrom),
        DENY_SYSCALL(__NR_recvmsg),
        DENY_SYSCALL(__NR_shutdown),
        DENY_SYSCALL(__NR_ptrace),
        DENY_SYSCALL(__NR_mount),
        DENY_SYSCALL(__NR_umount2),
        DENY_SYSCALL(__NR_setns),
        DENY_SYSCALL(__NR_unshare),
        DENY_SYSCALL(__NR_chroot),
        DENY_SYSCALL(__NR_pivot_root),
        DENY_SYSCALL(__NR_bpf),
        DENY_SYSCALL(__NR_perf_event_open),
        DENY_SYSCALL(__NR_keyctl),
        DENY_SYSCALL(__NR_open_by_handle_at),
        DENY_SYSCALL(__NR_name_to_handle_at),
        DENY_SYSCALL(__NR_userfaultfd),
        DENY_SYSCALL(__NR_io_uring_setup),
        DENY_SYSCALL(__NR_pidfd_getfd),
        DENY_SYSCALL(__NR_process_vm_readv),
        DENY_SYSCALL(__NR_process_vm_writev),
        DENY_SYSCALL(__NR_fork),
        DENY_SYSCALL(__NR_vfork),
#ifdef __NR_clone3
        /*
         * glibc falls back from clone3() to clone() only when clone3 returns
         * ENOSYS. Return that code so the filter below can restrict clone()
         * to threads while allowing Node/V8's thread pool to start.
         */
        BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, __NR_clone3, 0, 1),
        BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_ERRNO | (ENOSYS & SECCOMP_RET_DATA)),
#endif
        DENY_SYSCALL(__NR_execve),
#ifdef __NR_execveat
        DENY_SYSCALL(__NR_execveat),
#endif
        BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, __NR_clone, 0, 6),
        BPF_STMT(BPF_LD | BPF_W | BPF_ABS, offsetof(struct seccomp_data, args[0])),
        BPF_JUMP(BPF_JMP | BPF_JSET | BPF_K, CLONE_THREAD, 1, 0),
        BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_ERRNO | (EPERM & SECCOMP_RET_DATA)),
        BPF_JUMP(BPF_JMP | BPF_JSET | BPF_K,
                 CLONE_NEWNS | CLONE_NEWCGROUP | CLONE_NEWUTS | CLONE_NEWIPC |
                 CLONE_NEWUSER | CLONE_NEWPID | CLONE_NEWNET,
                 0, 1),
        BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_ERRNO | (EPERM & SECCOMP_RET_DATA)),
        BPF_STMT(BPF_LD | BPF_W | BPF_ABS, offsetof(struct seccomp_data, nr)),
        BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_ALLOW),
    };
    struct sock_fprog program = {
        .len = (unsigned short)(sizeof(filter) / sizeof(filter[0])),
        .filter = filter,
    };
    if (prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, &program) != 0)
        die("install seccomp filter");
}

#ifndef TDC_SANDBOX_LIBRARY
int main(int argc, char **argv) {
    if (argc < 2) {
        fprintf(stderr, "usage: tdc_sandbox NODE [ARGS...]\n");
        return 2;
    }

    if (setgroups(0, NULL) != 0) die("clear supplementary groups");
    if (setgid(65534) != 0) die("drop group privileges");
    if (setuid(65534) != 0) die("drop user privileges");
    if (prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0)
        die("set no-new-privileges");
    if (prctl(PR_SET_PDEATHSIG, SIGKILL, 0, 0, 0) != 0)
        die("set parent-death signal");

    set_limit(RLIMIT_CORE, 0, "disable core dumps");
    set_limit(RLIMIT_CPU, 25, "limit CPU time");
    set_limit(RLIMIT_FSIZE, 4 * 1024 * 1024, "limit output files");
    set_limit(RLIMIT_NOFILE, 64, "limit open files");
    set_limit(RLIMIT_NPROC, 32, "limit process count");

    if (setenv("LD_PRELOAD", "/usr/local/lib/tdc_sandbox.so", 1) != 0)
        die("set sandbox preload");

    execv(argv[1], &argv[1]);
    die("exec node");
}
#else
__attribute__((constructor, used)) static void restrict_node_runtime(void) {
    if (geteuid() != 65534 || getegid() != 65534) {
        fprintf(stderr, "tdc sandbox privilege drop failed\n");
        _exit(126);
    }
    restrict_filesystem();
    restrict_syscalls();
}
#endif
