#define _DEFAULT_SOURCE
#include <arpa/inet.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <termios.h>
#include <unistd.h>

enum { TCP_PORT = 8080, UDP_PORT = 8081, LED0_BIT = 1 << 3, BEEP_BIT = 1 << 1, KEY0_BIT = 1 << 18 };

struct board {
    volatile uint32_t *gpio1;
    volatile uint32_t *gpio5;
};

struct line {
    char data[64];
    size_t size;
    bool overflow;
};

static void set_outputs(struct board board, bool enabled)
{
    if (enabled) {
        board.gpio1[0] &= ~LED0_BIT;  /* LED0 低电平点亮 */
        board.gpio5[0] |= BEEP_BIT;
    } else {
        board.gpio1[0] |= LED0_BIT;
        board.gpio5[0] &= ~BEEP_BIT;
    }
}

static const char *reply(struct board board, const char *command)
{
    if (strcmp(command, "LED ON") == 0) {
        set_outputs(board, true);
        return "OK LED ON BEEP ON\n";
    }
    if (strcmp(command, "LED OFF") == 0) {
        set_outputs(board, false);
        return "OK LED OFF BEEP OFF\n";
    }
    if (strcmp(command, "STATE") == 0) {
        bool led = !(board.gpio1[0] & LED0_BIT);
        bool beep = board.gpio5[0] & BEEP_BIT;
        if (led)
            return beep ? "LED ON BEEP ON\n" : "LED ON BEEP OFF\n";
        return beep ? "LED OFF BEEP ON\n" : "LED OFF BEEP OFF\n";
    }
    return "ERR COMMAND\n";
}

static void feed(struct board board, struct line *line, int fd, const char *data, size_t size)
{
    for (size_t i = 0; i < size; ++i) {
        if (data[i] == '\n') {
            line->data[line->size] = 0;
            const char *message = line->overflow ? "ERR LENGTH\n" : reply(board, line->data);
            (void)write(fd, message, strlen(message));
            *line = (struct line){0};
        } else if (data[i] != '\r') {
            if (line->size < sizeof(line->data) - 1)
                line->data[line->size++] = data[i];
            else
                line->overflow = true;
        }
    }
}

static int bound_socket(int type, uint16_t port)
{
    int fd = socket(AF_INET, type, 0);
    if (fd < 0)
        return -1;
    int yes = 1;
    if (setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &yes, sizeof(yes)) < 0) {
        close(fd);
        return -1;
    }
    struct sockaddr_in address = {0};
    address.sin_family = AF_INET;
    address.sin_port = htons(port);
    address.sin_addr.s_addr = htonl(INADDR_ANY);
    if (bind(fd, (struct sockaddr *)&address, sizeof(address)) < 0) {
        close(fd);
        return -1;
    }
    return fd;
}

int main(void)
{
    int mem = open("/dev/mem", O_RDWR | O_SYNC);
    if (mem < 0) {
        perror("/dev/mem");
        return 1;
    }
    volatile uint32_t *ccm = mmap(NULL, 4096, PROT_READ | PROT_WRITE, MAP_SHARED, mem, 0x020c4000);
    volatile uint32_t *mux = mmap(NULL, 4096, PROT_READ | PROT_WRITE, MAP_SHARED, mem, 0x020e0000);
    volatile uint32_t *snvs = mmap(NULL, 4096, PROT_READ | PROT_WRITE, MAP_SHARED, mem, 0x02290000);
    struct board board = {
        mmap(NULL, 4096, PROT_READ | PROT_WRITE, MAP_SHARED, mem, 0x0209c000),
        mmap(NULL, 4096, PROT_READ | PROT_WRITE, MAP_SHARED, mem, 0x020ac000),
    };
    close(mem);
    if (ccm == MAP_FAILED || mux == MAP_FAILED || snvs == MAP_FAILED ||
        board.gpio1 == MAP_FAILED || board.gpio5 == MAP_FAILED) {
        perror("mmap");
        return 1;
    }
    ccm[0x6c / 4] |= 3u << 26;  /* GPIO1 时钟 */
    ccm[0x74 / 4] |= 3u << 30;  /* GPIO5 时钟 */
    mux[0x68 / 4] = 5;
    snvs[0x0c / 4] = 5;
    set_outputs(board, false);
    board.gpio1[1] = (board.gpio1[1] | LED0_BIT) & ~KEY0_BIT;
    board.gpio5[1] |= BEEP_BIT;

    int listener = bound_socket(SOCK_STREAM, TCP_PORT);
    int udp = bound_socket(SOCK_DGRAM, UDP_PORT);
    if (listener < 0 || udp < 0 || listen(listener, 2) < 0) {
        perror("network");
        return 1;
    }
    signal(SIGPIPE, SIG_IGN);

    struct termios term;
    int uart = -1;
    if (tcgetattr(STDIN_FILENO, &term) == 0) {
        cfmakeraw(&term);
        if (tcsetattr(STDIN_FILENO, TCSANOW, &term) == 0)
            uart = STDIN_FILENO;
    }
    puts("\r\nBOARD-DEMO-READY");
    fflush(stdout);

    struct pollfd inputs[] = {
        {listener, POLLIN, 0}, {udp, POLLIN, 0}, {uart, POLLIN, 0}, {-1, POLLIN, 0},
    };
    struct line tcp_line = {0};
    struct line tty_line = {0};
    struct sockaddr_in udp_peer = {0};
    socklen_t peer_size = 0;
    bool previous = (board.gpio1[2] & KEY0_BIT) != 0;

    for (;;) {
        if (poll(inputs, 4, 25) < 0) {
            perror("poll");
            return 1;
        }
        if (inputs[0].revents & POLLIN) {
            int next = accept(listener, NULL, NULL);
            if (next >= 0) {
                if (inputs[3].fd >= 0)
                    close(inputs[3].fd);
                inputs[3].fd = next;
                inputs[3].revents = 0;
                tcp_line = (struct line){0};
            }
        }
        char data[128];
        if (inputs[1].revents & POLLIN) {
            peer_size = sizeof(udp_peer);
            ssize_t count = recvfrom(udp, data, sizeof(data) - 1, 0,
                                     (struct sockaddr *)&udp_peer, &peer_size);
            if (count > 0) {
                while (count > 0 && (data[count - 1] == '\r' || data[count - 1] == '\n'))
                    --count;
                data[count] = 0;
                const char *message = reply(board, data);
                sendto(udp, message, strlen(message), 0, (struct sockaddr *)&udp_peer, peer_size);
            }
        }
        if (inputs[2].revents & POLLIN) {
            ssize_t count = read(uart, data, sizeof(data));
            if (count > 0)
                feed(board, &tty_line, STDOUT_FILENO, data, (size_t)count);
        }
        if (inputs[3].revents & (POLLIN | POLLHUP | POLLERR)) {
            int client = inputs[3].fd;
            ssize_t count = read(client, data, sizeof(data));
            if (count > 0) {
                feed(board, &tcp_line, client, data, (size_t)count);
            } else {
                close(client);
                inputs[3].fd = -1;
            }
        }
        bool level = (board.gpio1[2] & KEY0_BIT) != 0;
        if (previous && !level) {
            static const char key[] = "KEY0 PRESSED\n";
            (void)write(STDOUT_FILENO, key, sizeof(key) - 1);
            if (inputs[3].fd >= 0)
                (void)write(inputs[3].fd, key, sizeof(key) - 1);
            if (peer_size > 0)
                sendto(udp, key, sizeof(key) - 1, 0, (struct sockaddr *)&udp_peer, peer_size);
        }
        previous = level;
    }
}
