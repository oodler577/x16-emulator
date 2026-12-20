/* SPDX-License-Identifier: BSD-2-Clause
 * Small X16 PETSCII terminal for Meatloaf/FujiNet IEC device 16.
 * Original X16 client. It uses the public IEC network protocol.
 */
#include <6502.h>
#include <cbm.h>
#include <conio.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <time.h>

#define IFR (*(volatile unsigned char *)0x9f0d)
#define IER (*(volatile unsigned char *)0x9f0e)
#define PCR (*(volatile unsigned char *)0x9f0c)
#define SRQ 0x10
#define DATA_LFN 2
#define STATUS_LFN 15
#define NET_DEVICE 16
static unsigned char irq_stack[128];
static volatile unsigned char pending;
static unsigned char old_ier, old_pcr;
static char url[160];
static unsigned char buf[128], status[4];

static unsigned char irq(void)
{
    if (IFR & SRQ) {
        IFR = SRQ;
        pending = 1;
    }
    // Preserve KERNAL video, keyboard, timer and other interrupt handling.
    return IRQ_NOT_HANDLED;
}
static void start_irq(void)
{
    old_ier = IER;
    old_pcr = PCR;
    set_irq(irq, irq_stack, sizeof irq_stack);
    PCR = old_pcr & (unsigned char)~SRQ;
    IFR = SRQ;
    IER = 0x80 | SRQ;
}
static void stop_irq(void)
{
    IER = SRQ;
    IFR = SRQ;
    PCR = (PCR & (unsigned char)~SRQ) | (old_pcr & SRQ);
    if (old_ier & SRQ) IER = 0x80 | SRQ;
    reset_irq();
}
static int read_status(void)
{
    int n;
    // Real firmware's command tokenizer is case-sensitive after converting
    // PETSCII to UTF-8; cc65 lowercase emits the corresponding PETSCII bytes.
    // Native Meatloaf accepts either spelling.
    if (cbm_open(STATUS_LFN,NET_DEVICE,15,"statusb,2")) return -1;
    n=cbm_read(STATUS_LFN,status,sizeof status);
    cbm_close(STATUS_LFN);
    return n==sizeof status?0:-1;
}
static void get_url(void)
{
    unsigned char c, n=0;
    cputs("TCP or Telnet URL (host:port)\r\nESC returns to BASIC.\r\n> ");
    for (;;) {
        c=cgetc();
        if(c==13) break;
        if(c==27) { n=0; break; }
        if(c==20 || c==8) { if(n) { n--; cputc(20); } }
        else if(c>=32 && n<sizeof url-1) { url[n++]=c; cputc(c); }
    }
    url[n]=0;
    cputs("\r\n");
}
int main(void)
{
    unsigned count, i;
    int n;
    clock_t now, last;
    unsigned char c, seen_connected=0;
    clrscr();
    cputs("MEATLOAF X16 TERMINAL\r\nIEC DEVICE 16 / CHANNEL 2\r\n\r\n");
    get_url();
    if(!*url) return 0;
    if(cbm_open(DATA_LFN,NET_DEVICE,2,url)) {
        cputs("Cannot open device 16.\r\n");
        return 1;
    }
    cputs("Connecting... F1 disconnects.\r\n");
    start_irq();
    pending=1;
    last=clock();
    for (;;) {
        now=clock();
        // SRQ is a hint. A periodic foreground poll also catches a missed
        // pulse, connection failure, or a peer that closed without new data.
        if(pending || (clock_t)(now-last)>=CLOCKS_PER_SEC/5) {
            pending=0;
            last=now;
            if(read_status()) {
                cputs("\r\nNetwork status unavailable.\r\n");
                break;
            }
            count=(unsigned)status[0]|((unsigned)status[1]<<8);
            if(status[2]&&!seen_connected) {
                seen_connected=1;
                cputs("Connected.\r\n");
            }
            if(count) {
                if(count>sizeof buf) count=sizeof buf;
                n=cbm_read(DATA_LFN,buf,count);
                if(n<0) { cputs("\r\nRead failed.\r\n"); break; }
                for(i=0;i<(unsigned)n;i++) cbm_k_bsout(buf[i]);
                if(n>0) pending=1;
            } else if(!status[2]&&(seen_connected||status[3]>1)) {
                cprintf("\r\nDisconnected (status %u).\r\n",status[3]);
                break;
            }
        }
        if(kbhit()) {
            c=cgetc();
            if(c==133) break;  // F1
            if(seen_connected && cbm_write(DATA_LFN,&c,1)!=1) {
                cputs("\r\nWrite failed.\r\n"); break;
            }
        }
    }
    stop_irq();
    cbm_close(DATA_LFN);
    cputs("\r\nTerminal closed.\r\n");
    return 0;
}
