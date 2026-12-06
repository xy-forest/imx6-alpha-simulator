typedef unsigned int uint32_t;
#define REG(address) (*(volatile uint32_t *)(address))

void led_main(void)
{
    REG(0x020c406c) |= 3u << 26;
    REG(0x020e0068) = 5;
    REG(0x0209c004) |= 1u << 3;
    REG(0x02098004) = 7u << 12;
    REG(0x02098000) = 0x749;

    for (;;) {
        REG(0x0209c000) ^= 1u << 3;
        uint32_t previous = REG(0x02098024);
        while (REG(0x02098024) - previous < 750000u) {
        }
    }
}
