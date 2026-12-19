// SPDX-License-Identifier: BSD-2-Clause
// Native IEC device 16. A bounded stream adapter over the existing threaded
// host socket transport. All IEC and SRQ timing is on the emulated clock.
#include "meatloaf_network.h"
#include "iec_bus.h"
#include "net_socket.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <SDL.h>

enum { RX_CAP=16384, TX_CAP=16384, UDP_CAP=8192, SUCCESS=1, EOF_ERROR=136,
       GENERAL_ERROR=144, BAD_SPEC=165, NOT_CONNECTED=207 };
typedef struct {
    net_socket *socket;
    bool open, telnet, udp, translate, closing, udp_pending, udp_overflow;
    uint32_t close_started;
    uint8_t error, tel_state, tel_op;
    uint8_t rx[RX_CAP], tx[TX_CAP], datagram[UDP_CAP];
    unsigned rx_head, rx_count, tx_head, tx_count, reading, datagram_len;
    uint8_t remote_opt[256], local_opt[256];
} channel;
static channel channels[15];
static char command[256], reply[80];
static unsigned command_len, reply_pos, reply_len, status_ch=2, tick_count;
static bool command_overflow, binary_status, srq_low;
static uint8_t command_error;

static char text_char(unsigned char c)
{
    // PETSCII command text. Case-insensitive schemes and command words.
    if (c>=0x41&&c<=0x5a) return (char)(c+32);
    if (c>=0xc1&&c<=0xda) return (char)(c-128);
    return (char)c;
}
static bool eq(const char *a,const char *b)
{
    while (*a&&*b) {
        char ca=*a++, cb=*b++;
        if(ca>='A'&&ca<='Z') ca+=32;
        if(cb>='A'&&cb<='Z') cb+=32;
        if(ca!=cb) return false;
    }
    return !*a&&!*b;
}
static bool connected(channel *c) { return !c->closing&&net_socket_state(c->socket)==NET_CONNECTED; }
static void reset_channel(channel *c)
{
    net_socket *socket=c->socket;
    net_socket_disconnect(socket);
    memset(c,0,sizeof *c);
    c->socket=socket;
}
void ml_net_reset(void)
{
    for(unsigned i=0;i<15;i++) reset_channel(&channels[i]);
    command_len=reply_pos=reply_len=tick_count=0;
    status_ch=2; command_error=0; binary_status=command_overflow=srq_low=false;
    iec_bus_srq(IEC_BUS_MEATLOAF,true);
}
void ml_net_shutdown(void)
{
    ml_net_reset();
    for(unsigned i=0;i<15;i++) {
        net_socket_destroy(channels[i].socket);
        channels[i].socket=NULL;
    }
}
static bool push_tx(channel *c,uint8_t b)
{
    if(c->tx_count==TX_CAP) return false;
    c->tx[(c->tx_head+c->tx_count++)%TX_CAP]=b;
    return true;
}
static void tel_reply(channel *c,uint8_t op,uint8_t opt)
{
    push_tx(c,255); push_tx(c,op); push_tx(c,opt);
}
// Telnet command framing is independent of socket packet boundaries. Accept
// binary, echo (remote) and suppress-go-ahead, refuse unsupported options.
static int tel_input(channel *c,uint8_t b)
{
    switch(c->tel_state) {
    case 0: if(b==255) { c->tel_state=1; return -1; } return b;
    case 1:
        if(b==255) { c->tel_state=0; return 255; }
        if(b>=251&&b<=254) { c->tel_op=b; c->tel_state=2; }
        else c->tel_state=b==250?3:0;
        break;
    case 2:
        if(c->tel_op==251) {
            bool ok=b==0||b==1||b==3;
            if(!c->remote_opt[b]) tel_reply(c,ok?253:254,b);
            c->remote_opt[b]=ok?1:2;
        } else if(c->tel_op==253) {
            bool ok=b==0||b==3;
            if(!c->local_opt[b]) tel_reply(c,ok?251:252,b);
            c->local_opt[b]=ok?1:2;
        } else if(c->tel_op==252) {
            if(c->remote_opt[b]==1) tel_reply(c,254,b);
            c->remote_opt[b]=0;
        } else {
            if(c->local_opt[b]==1) tel_reply(c,252,b);
            c->local_opt[b]=0;
        }
        c->tel_state=0; break;
    case 3: if(b==255) c->tel_state=4; break;
    case 4: c->tel_state=b==240?0:3; break;
    }
    return -1;
}
static void queue_udp(channel *c)
{
    if(!c->udp_pending||c->datagram_len+2>TX_CAP-c->tx_count) return;
    push_tx(c,(uint8_t)(c->datagram_len>>8));
    push_tx(c,(uint8_t)c->datagram_len);
    for(unsigned i=0;i<c->datagram_len;i++) push_tx(c,c->datagram[i]);
    c->datagram_len=0; c->udp_pending=false;
}
static void service(channel *c)
{
    if(!c->open) return;
    int state=net_socket_state(c->socket);
    if(state==NET_FAILED) c->error=NOT_CONNECTED;
    else if(state==NET_CLOSED) c->error=EOF_ERROR;
    if(c->udp) queue_udp(c);
    while(c->tx_count&&net_socket_write(c->socket,c->tx[c->tx_head])) {
        c->tx_head=(c->tx_head+1)%TX_CAP; c->tx_count--;
    }
    if(c->closing) {
        if((!c->udp_pending&&!c->tx_count&&!net_socket_pending(c->socket)) ||
           (state!=NET_CONNECTED&&state!=NET_DIALING) ||
           SDL_GetTicks()-c->close_started>=4000) reset_channel(c);
        return;
    }
    if(c->udp) {
        // One datagram per IEC write transaction. The transport supplies a
        // complete length-prefixed packet atomically; expose one at a time.
        if(!c->rx_count&&net_socket_available(c->socket)>=2) {
            int high=net_socket_read(c->socket), low=net_socket_read(c->socket);
            unsigned len=((unsigned)high<<8)|(unsigned)low;
            if(high<0||low<0||len>UDP_CAP||net_socket_available(c->socket)<len) {
                c->error=GENERAL_ERROR; net_socket_disconnect(c->socket); return;
            }
            c->rx_head=0;
            for(unsigned i=0;i<len;i++) {
                int b=net_socket_read(c->socket);
                if(c->translate) {
                    if(b>='a'&&b<='z') b-=32;
                    else if(b>='A'&&b<='Z') b+=128;
                }
                c->rx[i]=(uint8_t)b;
            }
            c->rx_count=len;
        }
        return;
    }
    // Leave room to answer one Telnet option. The underlying worker applies
    // TCP receive backpressure when this guest-side ring becomes full.
    while(c->rx_count<RX_CAP&&(!c->telnet||c->tx_count<=TX_CAP-3)) {
        int b=net_socket_read(c->socket);
        if(b<0) break;
        if(c->telnet) b=tel_input(c,(uint8_t)b);
        if(b<0) continue;
        if(c->translate) {
            if(b>='a'&&b<='z') b-=32;
            else if(b>='A'&&b<='Z') b+=128;
        }
        c->rx[(c->rx_head+c->rx_count++)%RX_CAP]=(uint8_t)b;
    }
}
void ml_net_tick(void)
{
    // Release after precisely one IEC tick (one microsecond).
    if(srq_low) { iec_bus_srq(IEC_BUS_MEATLOAF,true); srq_low=false; }
    if(++tick_count%1000) return;
    bool pending=false;
    for(unsigned i=0;i<15;i++) {
        service(&channels[i]);
        pending |= channels[i].rx_count!=0;
    }
    if(tick_count>=10000) {
        tick_count=0;
        if(pending&&iec_srq_enabled) { iec_bus_srq(IEC_BUS_MEATLOAF,false); srq_low=true; }
    }
}
static void execute(void)
{
    command[command_len]=0;
    if(command_overflow) { command_error=BAD_SPEC; goto end; }
    char *arg=strchr(command,',');
    if(!arg) { command_error=BAD_SPEC; goto end; }
    *arg++=0;
    char *tail;
    unsigned long ch=strtoul(arg,&tail,10);
    if(tail==arg||ch>=15) { command_error=BAD_SPEC; goto end; }
    if((eq(command,"status")||eq(command,"statusb"))&&!*tail) {
        status_ch=(unsigned)ch; binary_status=eq(command,"statusb"); command_error=0;
    } else if(eq(command,"settrans")&&*tail==','&&(eq(tail+1,"0")||eq(tail+1,"4"))) {
        channels[ch].translate=tail[1]=='4'; command_error=0;
    } else command_error=BAD_SPEC;
end:
    command_len=0; command_overflow=false;
}
void ml_net_open(unsigned n,const char *raw)
{
    if(n==15) {
        command_len=0; command_overflow=false;
        for(;*raw;raw++) {
            if(command_len==sizeof(command)-1) { command_overflow=true; break; }
            command[command_len++]=text_char((uint8_t)*raw);
        }
        if(command_len||command_overflow) execute();
        return;
    }
    channel *c=&channels[n];
    reset_channel(c);
    char spec[1025];
    size_t len=strlen(raw);
    if(len>=sizeof spec) { c->error=BAD_SPEC; return; }
    for(size_t i=0;i<=len;i++) spec[i]=text_char((uint8_t)raw[i]);
    char *host=strstr(spec,"://");
    if(!host) { c->error=BAD_SPEC; return; }
    *host=0; host+=3;
    c->telnet=eq(spec,"telnet"); c->udp=eq(spec,"udp");
    if(!c->telnet&&!c->udp&&!eq(spec,"tcp")) { c->error=BAD_SPEC; return; }
    char *port=NULL;
    if(*host=='[') {
        char *close=strchr(++host,']');
        if(!close) { c->error=BAD_SPEC; return; }
        *close=0;
        if(close[1]==':') port=close+2;
        else if(close[1]) { c->error=BAD_SPEC; return; }
    } else {
        port=strrchr(host,':');
        if(port) *port++=0;
    }
    if(!port&&c->telnet) port="23";
    char *tail=NULL;
    unsigned long number=port?strtoul(port,&tail,10):0;
    if(!*host||strpbrk(host," /@?#")||!port||!*port||!tail||*tail||number==0||number>65535) {
        c->error=BAD_SPEC; return;
    }
    if(!c->socket) c->socket=net_socket_create();
    c->open=net_socket_open(c->socket,host,port,c->udp?NET_UDP:NET_TCP,NULL,NULL);
    c->error=c->open?SUCCESS:NOT_CONNECTED;
    status_ch=n; command_error=0;
}
void ml_net_close(unsigned n)
{
    if(n<15) {
        channel *c=&channels[n];
        // CLOSE must not discard data just accepted from PRINT#. Drain the
        // host queue asynchronously, with a bounded wall-clock deadline.
        if(c->open&&(c->udp_pending||c->tx_count||net_socket_pending(c->socket))) {
            c->closing=true; c->close_started=SDL_GetTicks(); c->rx_count=c->reading=0;
        } else reset_channel(c);
    }
    else { command_len=0; command_overflow=false; }
}
bool ml_net_write(unsigned n,uint8_t b)
{
    if(n==15) {
        if(b==13||b==10) { if(command_len||command_overflow) execute(); }
        else if(command_len<sizeof(command)-1) command[command_len++]=text_char(b);
        else command_overflow=true;
        return true;
    }
    channel *c=&channels[n];
    int state=net_socket_state(c->socket);
    if(!c->open||c->closing||(state!=NET_CONNECTED&&state!=NET_DIALING)) {
        c->error=NOT_CONNECTED;
        return true; // channel status reports the failed write
    }
    if(c->translate) {
        if(b>=0x41&&b<=0x5a) b+=32;
        else if(b>=0xc1&&b<=0xda) b-=128;
    }
    if(c->udp) {
        if(c->udp_pending) return false;
        if(c->datagram_len<UDP_CAP) c->datagram[c->datagram_len++]=b;
        else c->udp_overflow=true;
        return true;
    }
    if(c->tx_count>TX_CAP-(c->telnet&&b==255?2u:1u)) return false;
    push_tx(c,b);
    if(c->telnet&&b==255) push_tx(c,b);
    return true;
}
void ml_net_end_write(unsigned n)
{
    if(n==15) {
        if(command_len||command_overflow) execute();
    } else if(channels[n].udp) {
        channel *c=&channels[n];
        if(c->udp_overflow) { c->error=GENERAL_ERROR; c->datagram_len=0; c->udp_overflow=false; }
        else if(c->datagram_len) { c->udp_pending=true; queue_udp(c); }
    }
}
void ml_net_begin_talk(unsigned n)
{
    if(n<15) { service(&channels[n]); channels[n].reading=channels[n].closing?0:channels[n].rx_count; return; }
    channel *c=&channels[status_ch];
    service(c);
    unsigned count=c->rx_count, conn=connected(c)?1:0;
    unsigned error=command_error?command_error:c->error?c->error:NOT_CONNECTED;
    reply_pos=0;
    if(binary_status) {
        reply[0]=(char)count; reply[1]=(char)(count>>8);
        reply[2]=(char)conn; reply[3]=(char)error; reply_len=4;
    } else reply_len=(unsigned)snprintf(reply,sizeof reply,"%u,%u,%u",count,conn,error);
    command_error=0;
}
int ml_net_peek(unsigned n,uint8_t *b,bool *last)
{
    if(n==15) {
        if(reply_pos>=reply_len) return -1;
        *b=(uint8_t)reply[reply_pos]; *last=reply_pos+1==reply_len; return 1;
    }
    channel *c=&channels[n];
    if(!c->reading) return -1;
    *b=c->rx[c->rx_head]; *last=c->reading==1; return 1;
}
void ml_net_consume(unsigned n)
{
    if(n==15) { if(reply_pos<reply_len) reply_pos++; return; }
    channel *c=&channels[n];
    if(c->reading&&c->rx_count) {
        c->rx_head=(c->rx_head+1)%RX_CAP; c->rx_count--; c->reading--;
    }
}
