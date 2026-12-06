#include <stdio.h>

int main(void)
{
    int sum = 0;
    for (int i = 1; i <= 10; ++i) {
        sum += i;
    }
    printf("Hello from ARM Linux over NFS. Sum = %d\n", sum);
    return sum == 55 ? 0 : 1;
}
