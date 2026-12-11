#include "restricted-worker-abi.h"

/* Keep these wire limits/types in sync with restricted-runtime.mjs. No JSON,
 * shell, paths, URLs, environment values or executable code cross this wire. */
#define TEXT_MAX 65536u
#define NAME_MAX_BYTES 128u
#define FRAME_MAX (17u + 2u * NAME_MAX_BYTES + 2u * TEXT_MAX)
enum { READY = 1, PROBE = 2, PROBED = 3, COMMAND = 4, EFFECT = 5, RESULT = 6, DONE = 7 };
enum { OP_TEXT = 0, OP_READ = 1, OP_WRITE = 2, OP_GET = 3 };
static unsigned char request[FRAME_MAX];
static unsigned char result[TEXT_MAX];

struct slice { const unsigned char *data; uint32_t size; };

static void timeout_exit(int signal_number)
{
    (void) signal_number;
    _exit(124);
}

static int transfer(int fd, unsigned char *data, size_t size, int writing)
{
    while (size != 0) {
        ssize_t count = CALL3(writing ? SYS_write : SYS_read, fd, data, size);
        if (count == -EINTR) continue;
        if (count <= 0) return -1;
        data += (size_t) count;
        size -= (size_t) count;
    }
    return 0;
}

static uint32_t get_u32(const unsigned char *p)
{
    return ((uint32_t) p[0] << 24) | ((uint32_t) p[1] << 16)
        | ((uint32_t) p[2] << 8) | (uint32_t) p[3];
}

static void put_u32(unsigned char *p, uint32_t value)
{
    p[0] = (unsigned char) (value >> 24);
    p[1] = (unsigned char) (value >> 16);
    p[2] = (unsigned char) (value >> 8);
    p[3] = (unsigned char) value;
}

static int send_header(unsigned char type, uint32_t size)
{
    unsigned char header[12] = { 'G', 'X', 'D', 'E', 1, type, 0, 0, 0, 0, 0, 0 };
    put_u32(header + 8, size);
    return transfer(STDOUT_FILENO, header, sizeof header, 1);
}

static int send_frame(unsigned char type, const unsigned char *data, uint32_t size)
{
    if (send_header(type, size) != 0) return -1;
    return transfer(STDOUT_FILENO, (unsigned char *) data, size, 1);
}

static int receive(unsigned char type, unsigned char *data, uint32_t maximum, uint32_t *size)
{
    unsigned char header[12];
    if (transfer(STDIN_FILENO, header, sizeof header, 0) != 0
        || header[0] != 'G' || header[1] != 'X' || header[2] != 'D' || header[3] != 'E'
        || header[4] != 1 || header[5] != type || header[6] != 0 || header[7] != 0) return -1;
    *size = get_u32(header + 8);
    if (*size > maximum) return -1;
    return transfer(STDIN_FILENO, data, *size, 0);
}

static int take_slice(const unsigned char **cursor, const unsigned char *end,
                      uint32_t maximum, struct slice *out)
{
    if ((size_t) (end - *cursor) < 4u) return -1;
    out->size = get_u32(*cursor);
    *cursor += 4;
    if (out->size > maximum || (size_t) (end - *cursor) < out->size) return -1;
    out->data = *cursor;
    *cursor += out->size;
    return 0;
}

static int name_valid(struct slice value)
{
    if (value.size == 0 || value.data[0] < 'a' || value.data[0] > 'z') return 0;
    for (uint32_t i = 1; i < value.size; ++i) {
        unsigned char c = value.data[i];
        if (!((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_' || c == '-')) return 0;
    }
    return 1;
}

static int utf8_valid(struct slice value)
{
    uint32_t i = 0;
    while (i < value.size) {
        uint32_t c = value.data[i++], minimum;
        unsigned int remaining;
        if (c < 0x80) continue;
        if (c >= 0xc2 && c <= 0xdf) { remaining = 1; minimum = 0x80; c &= 0x1f; }
        else if (c >= 0xe0 && c <= 0xef) { remaining = 2; minimum = 0x800; c &= 0x0f; }
        else if (c >= 0xf0 && c <= 0xf4) { remaining = 3; minimum = 0x10000; c &= 0x07; }
        else return 0;
        if (value.size - i < remaining) return 0;
        while (remaining-- != 0) {
            unsigned char next = value.data[i++];
            if ((next & 0xc0) != 0x80) return 0;
            c = (c << 6) | (next & 0x3f);
        }
        if (c < minimum || c > 0x10ffff || (c >= 0xd800 && c <= 0xdfff)) return 0;
    }
    return 1;
}

static int limit_resource(int resource, rlim_t value)
{
    struct rlimit limit = { value, value };
    return CALL2(SYS_setrlimit, resource, &limit);
}

static int startup(char **environment)
{
    uid_t real_uid, effective_uid, saved_uid;
    gid_t real_gid, effective_gid, saved_gid;
    if (CALL3(SYS_getresuid, &real_uid, &effective_uid, &saved_uid) != 0
        || CALL3(SYS_getresgid, &real_gid, &effective_gid, &saved_gid) != 0
        || real_uid == 0 || real_gid == 0 || real_uid != effective_uid || real_uid != saved_uid
        || real_gid != effective_gid || real_gid != saved_gid) return -1;
    if (environment[0] != NULL) return -1;
    long parent = CALL0(SYS_getppid);
    if (CALL5(SYS_prctl, PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0
        || CALL5(SYS_prctl, PR_GET_NO_NEW_PRIVS, 0, 0, 0, 0) != 1
        || CALL5(SYS_prctl, PR_SET_PDEATHSIG, SIGKILL, 0, 0, 0) != 0
        || CALL0(SYS_getppid) != parent) return -1;
    struct __user_cap_header_struct header = { _LINUX_CAPABILITY_VERSION_3, 0 };
    struct __user_cap_data_struct caps[2] = { { 0, 0, 0 }, { 0, 0, 0 } };
    if (CALL2(SYS_capget, &header, caps) != 0) return -1;
    for (size_t i = 0; i < 2; ++i)
        if (caps[i].effective || caps[i].permitted || caps[i].inheritable) return -1;
    for (int cap = 0; cap < 64; ++cap) {
        long ambient = CALL5(SYS_prctl, PR_CAP_AMBIENT, PR_CAP_AMBIENT_IS_SET, cap, 0, 0);
        if (ambient == -EINVAL && cap != 0) break;
        if (ambient != 0) return -1;
    }
    /* Erase the pinned executable descriptor as well as every other inherited
     * descriptor except the three host-created streams. No package data has
     * been read, and no host filesystem access is needed during trusted init. */
    if (CALL3(SYS_close_range, 3u, UINT_MAX, 0u) != 0) return -1;
    for (int fd = 0; fd <= 2; ++fd) {
        struct stat status;
        if (CALL2(SYS_fstat, fd, &status) != 0) return -1;
        if (S_ISSOCK(status.st_mode)) {
            int type, domain;
            socklen_t type_size = sizeof type, domain_size = sizeof domain;
            if (CALL5(SYS_getsockopt, fd, SOL_SOCKET, SO_TYPE, &type, &type_size) != 0
                || type_size != sizeof type || type != SOCK_STREAM
                || CALL5(SYS_getsockopt, fd, SOL_SOCKET, SO_DOMAIN, &domain, &domain_size) != 0
                || domain_size != sizeof domain || domain != AF_UNIX) return -1;
        } else if (!S_ISFIFO(status.st_mode)) return -1;
    }
    if (limit_resource(RLIMIT_CORE, 0) != 0 || limit_resource(RLIMIT_FSIZE, 0) != 0
        || limit_resource(RLIMIT_NOFILE, 3) != 0 || limit_resource(RLIMIT_NPROC, 0) != 0
        || limit_resource(RLIMIT_AS, 32u * 1024u * 1024u) != 0
        || limit_resource(RLIMIT_STACK, 1024u * 1024u) != 0 || limit_resource(RLIMIT_CPU, 2) != 0) return -1;
    struct kernel_sigaction timeout = { timeout_exit, SA_RESTORER, worker_sigreturn, 0 };
    struct kernel_sigaction ignored = { (void (*)(int)) 1, SA_RESTORER, worker_sigreturn, 0 };
    if (CALL4(SYS_rt_sigaction, SIGALRM, &timeout, NULL, sizeof timeout.mask) != 0
        || CALL4(SYS_rt_sigaction, SIGPIPE, &ignored, NULL, sizeof ignored.mask) != 0
        || CALL1(SYS_alarm, 12) < 0) return -1;

    /* From READY onward: read only stdin, write only stdout, and exit. No open,
     * socket, exec, clone, descriptor mutation, stderr output or privilege calls.
     * Bound both halves of the 64-bit fd argument, not just its low word. */
#define WORKER_ARCH AUDIT_ARCH_X86_64
#define ALLOW_SYSCALL(number) BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, (number), 0, 1), BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_ALLOW)
#define ALLOW_FD_SYSCALL(number, descriptor) \
    BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, (number), 0, 6), \
    BPF_STMT(BPF_LD | BPF_W | BPF_ABS, offsetof(struct seccomp_data, args[0]) + 4), \
    BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, 0, 0, 3), \
    BPF_STMT(BPF_LD | BPF_W | BPF_ABS, offsetof(struct seccomp_data, args[0])), \
    BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, (descriptor), 0, 1), \
    BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_ALLOW), \
    BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_KILL_PROCESS)
    struct sock_filter filter[] = {
        BPF_STMT(BPF_LD | BPF_W | BPF_ABS, offsetof(struct seccomp_data, arch)),
        BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, WORKER_ARCH, 1, 0),
        BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_KILL_PROCESS),
        BPF_STMT(BPF_LD | BPF_W | BPF_ABS, offsetof(struct seccomp_data, nr)),
        /* x32 shares AUDIT_ARCH_X86_64; never accept its syscall-number bit. */
        BPF_JUMP(BPF_JMP | BPF_JSET | BPF_K, 0x40000000u, 0, 1),
        BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_KILL_PROCESS),
        ALLOW_FD_SYSCALL(SYS_read, STDIN_FILENO),
        ALLOW_FD_SYSCALL(SYS_write, STDOUT_FILENO),
        ALLOW_SYSCALL(SYS_exit), ALLOW_SYSCALL(SYS_exit_group), ALLOW_SYSCALL(SYS_rt_sigreturn),
        BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_KILL_PROCESS)
    };
#undef ALLOW_FD_SYSCALL
#undef ALLOW_SYSCALL
    _Static_assert(sizeof filter / sizeof filter[0] <= 4096, "seccomp filter length bound");
    struct sock_fprog program = { (unsigned short) (sizeof filter / sizeof filter[0]), filter };
    return CALL5(SYS_prctl, PR_SET_SECCOMP, SECCOMP_MODE_FILTER, &program, 0, 0);
}

static int command(void)
{
    uint32_t size;
    if (receive(COMMAND, request, FRAME_MAX, &size) != 0 || size < 17u) return -1;
    unsigned char op = request[0];
    const unsigned char *cursor = request + 1, *end = request + size;
    struct slice name, resource, value, input;
    if (take_slice(&cursor, end, NAME_MAX_BYTES, &name) != 0
        || take_slice(&cursor, end, NAME_MAX_BYTES, &resource) != 0
        || take_slice(&cursor, end, TEXT_MAX, &value) != 0
        || take_slice(&cursor, end, TEXT_MAX, &input) != 0 || cursor != end
        || !name_valid(name) || !utf8_valid(value) || !utf8_valid(input)) return -1;
    if (op == OP_TEXT) {
        if (resource.size != 0) return -1;
        return send_frame(DONE, value.data, value.size);
    }
    if (op < OP_READ || op > OP_GET || value.size != 0 || !name_valid(resource)) return -1;
    uint32_t input_size = op == OP_WRITE ? input.size : 0;
    unsigned char length[4];
    if (send_header(EFFECT, 9u + resource.size + input_size) != 0
        || transfer(STDOUT_FILENO, &op, 1, 1) != 0) return -1;
    put_u32(length, resource.size);
    if (transfer(STDOUT_FILENO, length, sizeof length, 1) != 0
        || transfer(STDOUT_FILENO, (unsigned char *) resource.data, resource.size, 1) != 0) return -1;
    put_u32(length, input_size);
    if (transfer(STDOUT_FILENO, length, sizeof length, 1) != 0
        || transfer(STDOUT_FILENO, (unsigned char *) input.data, input_size, 1) != 0
        || receive(RESULT, result, TEXT_MAX, &size) != 0) return -1;
    struct slice output = { result, size };
    if (!utf8_valid(output)) return -1;
    return send_frame(DONE, result, size);
}

static int argument_is(const char *value, const char *expected)
{
    while (*expected != '\0' && *value == *expected) { ++value; ++expected; }
    return *value == *expected;
}

static void worker_entry(const unsigned long *stack)
{
    if (stack[0] != 2) _exit(125);
    char **argv = (char **) (stack + 1);
    int probe = argument_is(argv[1], "--probe");
    if (argv[2] != NULL || (!probe && !argument_is(argv[1], "--command"))
        || startup(argv + 3) != 0 || send_frame(READY, NULL, 0) != 0) _exit(125);
    if (probe) {
        uint32_t size;
        if (receive(PROBE, request, 0, &size) != 0 || send_frame(PROBED, NULL, 0) != 0) _exit(125);
        _exit(0);
    }
    _exit(command() == 0 ? 0 : 125);
}
