/* Local declarations of the Linux x86-64 syscall ABI, not a C runtime.
 * No system, compiler or Linux UAPI headers are included. Numeric interface
 * values and layouts are documented in the build's LEGAL.json references.
 * This file does not change the licensing of the project's first-party code. */
#ifndef GXDE_RESTRICTED_WORKER_ABI_H
#define GXDE_RESTRICTED_WORKER_ABI_H
#if !defined(__linux__) || !defined(__x86_64__) || defined(__ILP32__)
#error The restricted worker requires native Linux x86-64 LP64
#endif

typedef unsigned int uint32_t;
typedef unsigned long size_t;
typedef long ssize_t;
typedef unsigned int uid_t;
typedef unsigned int gid_t;
typedef unsigned int socklen_t;
typedef unsigned long rlim_t;
#define NULL ((void *) 0)
#define UINT_MAX 0xffffffffu
#define offsetof(type, member) __builtin_offsetof(type, member)
_Static_assert(sizeof(long) == 8 && sizeof(void *) == 8 && sizeof(uint32_t) == 4,
               "Linux x86-64 LP64 ABI required");

enum {
    STDIN_FILENO = 0, STDOUT_FILENO = 1, EINTR = 4, EINVAL = 22,
    SYS_read = 0, SYS_write = 1, SYS_fstat = 5, SYS_rt_sigaction = 13,
    SYS_rt_sigreturn = 15, SYS_alarm = 37, SYS_getsockopt = 55, SYS_exit = 60,
    SYS_getppid = 110, SYS_getresuid = 118, SYS_getresgid = 120, SYS_capget = 125,
    SYS_prctl = 157, SYS_setrlimit = 160, SYS_exit_group = 231, SYS_close_range = 436,
    SIGKILL = 9, SIGPIPE = 13, SIGALRM = 14, SA_RESTORER = 0x04000000,
    PR_SET_PDEATHSIG = 1, PR_SET_SECCOMP = 22, PR_SET_NO_NEW_PRIVS = 38,
    PR_GET_NO_NEW_PRIVS = 39, PR_CAP_AMBIENT = 47, PR_CAP_AMBIENT_IS_SET = 1,
    SOL_SOCKET = 1, SO_TYPE = 3, SO_DOMAIN = 39, SOCK_STREAM = 1, AF_UNIX = 1,
    RLIMIT_CPU = 0, RLIMIT_FSIZE = 1, RLIMIT_STACK = 3, RLIMIT_CORE = 4,
    RLIMIT_NPROC = 6, RLIMIT_NOFILE = 7, RLIMIT_AS = 9,
    SECCOMP_MODE_FILTER = 2,
    BPF_LD = 0x00, BPF_W = 0x00, BPF_ABS = 0x20, BPF_JMP = 0x05,
    BPF_JEQ = 0x10, BPF_JSET = 0x40, BPF_K = 0x00, BPF_RET = 0x06
};
#define AUDIT_ARCH_X86_64 0xc000003eu
#define SECCOMP_RET_ALLOW 0x7fff0000u
#define SECCOMP_RET_KILL_PROCESS 0x80000000u
#define _LINUX_CAPABILITY_VERSION_3 0x20080522u
#define S_ISSOCK(mode) (((mode) & 0170000u) == 0140000u)
#define S_ISFIFO(mode) (((mode) & 0170000u) == 0010000u)
#define BPF_STMT(code, value) { (code), 0, 0, (value) }
#define BPF_JUMP(code, value, yes, no) { (code), (yes), (no), (value) }

struct rlimit { unsigned long current, maximum; };
struct __user_cap_header_struct { uint32_t version; int pid; };
struct __user_cap_data_struct { uint32_t effective, permitted, inheritable; };
struct stat {
    unsigned long device, inode, links;
    unsigned int st_mode, uid, gid, padding;
    unsigned long special_device;
    long size, block_size, blocks;
    unsigned long access_seconds, access_nanoseconds, modified_seconds,
        modified_nanoseconds, changed_seconds, changed_nanoseconds;
    long unused[3];
};
struct kernel_sigaction {
    void (*handler)(int);
    unsigned long flags;
    void (*restorer)(void);
    unsigned long mask;
};
struct sock_filter { unsigned short code; unsigned char jt, jf; uint32_t k; };
struct sock_fprog { unsigned short len; struct sock_filter *filter; };
struct seccomp_data { int nr; uint32_t arch; unsigned long instruction_pointer, args[6]; };
_Static_assert(sizeof(struct stat) == 144 && offsetof(struct stat, st_mode) == 24,
               "fstat ABI");
_Static_assert(sizeof(struct kernel_sigaction) == 32 && sizeof(struct rlimit) == 16,
               "signal and resource ABI");
_Static_assert(sizeof(struct __user_cap_header_struct) == 8
               && sizeof(struct __user_cap_data_struct) == 12, "capability ABI");
_Static_assert(sizeof(struct sock_filter) == 8 && sizeof(struct sock_fprog) == 16
               && offsetof(struct sock_fprog, filter) == 8, "filter ABI");
_Static_assert(sizeof(struct seccomp_data) == 64 && offsetof(struct seccomp_data, arch) == 4
               && offsetof(struct seccomp_data, args) == 16, "seccomp ABI");

/* Linux returns -errno directly; no libc errno storage, TLS or startup is used. */
static inline long kernel_call(long number, long a, long b, long c, long d, long e, long f)
{
    register long r10 __asm__("r10") = d;
    register long r8 __asm__("r8") = e;
    register long r9 __asm__("r9") = f;
    long result;
    __asm__ volatile ("syscall" : "=a" (result)
                      : "a" (number), "D" (a), "S" (b), "d" (c),
                        "r" (r10), "r" (r8), "r" (r9)
                      : "rcx", "r11", "cc", "memory");
    return result;
}
#define CALL0(n) kernel_call((n), 0, 0, 0, 0, 0, 0)
#define CALL1(n, a) kernel_call((n), (long) (a), 0, 0, 0, 0, 0)
#define CALL2(n, a, b) kernel_call((n), (long) (a), (long) (b), 0, 0, 0, 0)
#define CALL3(n, a, b, c) kernel_call((n), (long) (a), (long) (b), (long) (c), 0, 0, 0)
#define CALL4(n, a, b, c, d) kernel_call((n), (long) (a), (long) (b), (long) (c), (long) (d), 0, 0)
#define CALL5(n, a, b, c, d, e) kernel_call((n), (long) (a), (long) (b), (long) (c), (long) (d), (long) (e), 0)

static _Noreturn void _exit(int status)
{
    CALL1(SYS_exit_group, status);
    __builtin_trap();
}

static void worker_entry(const unsigned long *stack) __attribute__((used, noreturn));
extern void worker_sigreturn(void);
/* Pass the untouched kernel stack to C, align the call as required by SysV,
 * and never fall through to any compiler or system startup/termination code. */
__asm__(".text\n"
        ".global _start\n.type _start,@function\n"
        "_start:\n"
        "xor %ebp,%ebp\n"
        "mov %rsp,%rdi\n"
        "and $-16,%rsp\n"
        "call worker_entry\n"
        "ud2\n"
        ".size _start,.-_start\n"
        ".global worker_sigreturn\n.type worker_sigreturn,@function\n"
        "worker_sigreturn:\n"
        "mov $15,%eax\n"
        "syscall\n"
        "ud2\n"
        ".size worker_sigreturn,.-worker_sigreturn\n");
#endif
