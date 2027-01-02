/* Backup helper for the XIAO RP2040 in the Spotify keyboard.
 *
 * It runs from memory only (the .uf2 has no flash addresses), so what is on the flash chip stays as it is.
 * It reads the flash and sends it to the PC over USB HID, which needs no driver. It has no code that erases
 * or writes flash. With no command for a minute it restarts the keyboard with its own firmware.
 *
 * Reports are 64 bytes both ways, without a report ID.
 * PC -> helper:  'I' information   'S' block(u16) send a block of 2048 bytes   'R' restart   'B' boot mode
 * helper -> PC:  'I' protocol(u8) - - flash size(u32)
 *                'H' 0 block(u16) blank(u8) - - - crc32(u32)   then, if not blank, 35 times
 *                'D' number(u8) block(u16) data(60)
 */
#include "hardware/structs/clocks.h"
#include "hardware/structs/pll.h"
#include "hardware/structs/psm.h"
#include "hardware/structs/resets.h"
#include "hardware/structs/timer.h"
#include "hardware/structs/usb.h"
#include "hardware/structs/usb_dpram.h"
#include "hardware/structs/watchdog.h"
#include "hardware/structs/xosc.h"

#define SET(reg) (*(io_rw_32 *)((uintptr_t)&(reg) | 0x2000))
#define CLR(reg) (*(io_rw_32 *)((uintptr_t)&(reg) | 0x3000))

#define FLASH ((const volatile uint8_t *)0x13000000)  /* past the cache: every read is a real one */
#define FLASH_SIZE (2u << 20)
#define BLOCK 2048u
#define DATA 60u
#define IDLE_US 60000000u

typedef unsigned char u8;
typedef unsigned short u16;

/* ---- start ---- */
extern u8 __bss_start__[], __bss_end__[];
int main(void);
void start(void);

__attribute__((naked, section(".start"), used)) void _entry(void) {
    __asm volatile("cpsid i\n ldr r0, =0x20040000\n mov sp, r0\n ldr r0, =start\n bx r0\n .ltorg\n");
}

void start(void) {
    for (volatile u8 *p = __bss_start__; p < __bss_end__; p++) *p = 0;
    main();
}

/* ---- functions in the chip's ROM ---- */
static void *rom(char a, char b) {
    typedef void *(*find_t)(u16 *table, uint32_t code);
    find_t find = (find_t)(uintptr_t)*(volatile u16 *)0x18;
    return find((u16 *)(uintptr_t)*(volatile u16 *)0x14, (uint32_t)a | (uint32_t)b << 8);
}

static void rom_call(char a, char b) { ((void (*)(void))rom(a, b))(); }

/* ---- clocks: crystal 12 MHz, system and USB 48 MHz ---- */
static void unreset(uint32_t bits) {
    CLR(resets_hw->reset) = bits;
    while (~resets_hw->reset_done & bits) {}
}

static void clocks(void) {
    CLR(clocks_hw->clk[clk_sys].ctrl) = 1;  /* off the PLL while it is set up */
    while (clocks_hw->clk[clk_sys].selected != 1) {}
    CLR(clocks_hw->clk[clk_ref].ctrl) = 3;
    while (clocks_hw->clk[clk_ref].selected != 1) {}

    xosc_hw->ctrl = 0xaa0;
    xosc_hw->startup = 47 * 64;  /* 64 times the usual wait: some boards have a slow crystal */
    SET(xosc_hw->ctrl) = 0xfab << 12;
    while (!(xosc_hw->status & XOSC_STATUS_STABLE_BITS)) {}
    clocks_hw->clk[clk_ref].ctrl = 2;
    while (clocks_hw->clk[clk_ref].selected != 4) {}

    SET(resets_hw->reset) = RESETS_RESET_PLL_USB_BITS;
    unreset(RESETS_RESET_PLL_USB_BITS);
    pll_usb_hw->cs = 1;
    pll_usb_hw->fbdiv_int = 100;  /* 1200 MHz / 5 / 5 */
    CLR(pll_usb_hw->pwr) = PLL_PWR_PD_BITS | PLL_PWR_VCOPD_BITS;
    while (!(pll_usb_hw->cs & PLL_CS_LOCK_BITS)) {}
    pll_usb_hw->prim = 5 << PLL_PRIM_POSTDIV1_LSB | 5 << PLL_PRIM_POSTDIV2_LSB;
    CLR(pll_usb_hw->pwr) = PLL_PWR_POSTDIVPD_BITS;

    clocks_hw->clk[clk_sys].div = 1 << 8;
    clocks_hw->clk[clk_sys].ctrl = CLOCKS_CLK_SYS_CTRL_AUXSRC_VALUE_CLKSRC_PLL_USB << CLOCKS_CLK_SYS_CTRL_AUXSRC_LSB;
    SET(clocks_hw->clk[clk_sys].ctrl) = 1;
    while (clocks_hw->clk[clk_sys].selected != 2) {}
    clocks_hw->clk[clk_usb].div = 1 << 8;
    clocks_hw->clk[clk_usb].ctrl = CLOCKS_CLK_USB_CTRL_ENABLE_BITS;  /* source 0 is the USB PLL */
    clocks_hw->clk[clk_peri].ctrl = CLOCKS_CLK_PERI_CTRL_ENABLE_BITS;

    watchdog_hw->tick = 12 | WATCHDOG_TICK_ENABLE_BITS;  /* the timer counts microseconds */
    unreset(RESETS_RESET_TIMER_BITS);
}

/* If the program ever hangs, the chip restarts after about 8 s with the keyboard's own firmware. */
static void guard(void) { watchdog_hw->load = 0xFFFFFF; }

static void guard_start(void) {
    watchdog_hw->tick = 12 | WATCHDOG_TICK_ENABLE_BITS;
    watchdog_hw->scratch[4] = 0;  /* an ordinary start, from flash */
    psm_hw->wdsel = PSM_WDSEL_BITS & ~(PSM_WDSEL_ROSC_BITS | PSM_WDSEL_XOSC_BITS);
    guard();
    SET(watchdog_hw->ctrl) = WATCHDOG_CTRL_ENABLE_BITS;
}

static uint32_t now(void) { return timer_hw->timerawl; }
static void wait_us(uint32_t us) { for (uint32_t t = now(); now() - t < us;) {} }

/* ---- USB ---- */
static const u8 DEV[18] = {18, 1, 0x00, 0x02, 0, 0, 0, 64, 0xFE, 0xCA, 0x42, 0x4B, 0x00, 0x01, 1, 2, 3, 1};
static const u8 REPORT[] = {0x06, 0x42, 0xFF, 0x09, 0x01, 0xA1, 0x01, 0x15, 0x00, 0x26, 0xFF, 0x00, 0x75, 0x08,
                            0x95, 0x40, 0x09, 0x02, 0x81, 0x02, 0x09, 0x03, 0x91, 0x02, 0xC0};
static const u8 CONF[41] = {
    9, 2, 41, 0, 1, 1, 0, 0x80, 250,
    9, 4, 0, 0, 2, 3, 0, 0, 0,
    9, 0x21, 0x11, 0x01, 0, 1, 0x22, sizeof REPORT, 0,
    7, 5, 0x81, 3, 64, 0, 1,
    7, 5, 0x02, 3, 64, 0, 1};
static const char *const TEXT[] = {"Pepinot", "Keyboard backup helper", "BACKUP1"};

#define IN_BUF (usb_dpram->epx_data)
#define OUT_BUF (usb_dpram->epx_data + 64)

static u8 address, configured, in_busy, in_pid, out_pid;
static u8 command[64], have_command;

static void give(io_rw_32 *ctrl, uint32_t v) {
    *ctrl = v;
    __asm volatile("nop\n nop\n nop\n nop\n nop\n nop");  /* the USB side must see the rest first */
    *ctrl = v | USB_BUF_CTRL_AVAIL;
}

static void copy(volatile u8 *to, const volatile u8 *from, uint32_t n) { while (n--) *to++ = *from++; }

static void answer(const u8 *data, uint32_t n, uint32_t wanted) {
    if (n > wanted) n = wanted;
    copy(usb_dpram->ep0_buf_a, data, n);
    /* EP0 has one buffer for both ways, but the host's closing packet is empty */
    give(&usb_dpram->ep_buf_ctrl[0].out, USB_BUF_CTRL_DATA1_PID);
    give(&usb_dpram->ep_buf_ctrl[0].in, n | USB_BUF_CTRL_FULL | USB_BUF_CTRL_DATA1_PID);
}

static void done(void) { give(&usb_dpram->ep_buf_ctrl[0].in, USB_BUF_CTRL_FULL | USB_BUF_CTRL_DATA1_PID); }

static void refuse(void) {
    SET(usb_hw->ep_stall_arm) = 3;
    usb_dpram->ep_buf_ctrl[0].out = USB_BUF_CTRL_STALL;
    usb_dpram->ep_buf_ctrl[0].in = USB_BUF_CTRL_STALL;
}

static void listen(void) {
    give(&usb_dpram->ep_buf_ctrl[2].out, 64 | (out_pid ? USB_BUF_CTRL_DATA1_PID : 0));
    out_pid ^= 1;
}

static void send(const u8 *data) {
    copy(IN_BUF, data, 64);
    in_busy = 1;
    give(&usb_dpram->ep_buf_ctrl[1].in, 64 | USB_BUF_CTRL_FULL | (in_pid ? USB_BUF_CTRL_DATA1_PID : 0));
    in_pid ^= 1;
}

static void setup(void) {
    u8 p[8];
    copy(p, usb_dpram->setup_packet, 8);
    uint32_t value = p[2] | p[3] << 8, wanted = p[6] | p[7] << 8;
    usb_dpram->ep_buf_ctrl[0].in = usb_dpram->ep_buf_ctrl[0].out = 0;
    uint32_t what = p[0] << 8 | p[1];
    if (what == 0x8006 || what == 0x8106) {
        u8 text[64];
        switch (value >> 8) {
            case 1: answer(DEV, sizeof DEV, wanted); return;
            case 2: answer(CONF, sizeof CONF, wanted); return;
            case 0x21: answer(CONF + 18, 9, wanted); return;
            case 0x22: answer(REPORT, sizeof REPORT, wanted); return;
            case 3: {
                uint32_t n = 2, i = value & 0xFF;
                if (i == 0) { text[2] = 0x09; text[3] = 0x04; n = 4; }
                else if (i <= 3) for (const char *s = TEXT[i - 1]; *s && n < 62; s++) { text[n++] = *s; text[n++] = 0; }
                else break;
                text[0] = n; text[1] = 3;
                answer(text, n, wanted);
                return;
            }
        }
        refuse();
    } else if (what == 0x0005) {  /* the new address counts once this is answered */
        address = value & 0x7F;
        done();
    } else if (what == 0x0009) {
        configured = value & 0xFF;
        in_busy = in_pid = out_pid = 0;
        usb_dpram->ep_buf_ctrl[1].in = usb_dpram->ep_buf_ctrl[2].out = 0;
        if (configured) {
            uint32_t base = EP_CTRL_ENABLE_BITS | EP_CTRL_INTERRUPT_PER_BUFFER | 3u << EP_CTRL_BUFFER_TYPE_LSB;
            usb_dpram->ep_ctrl[0].in = base | 0x180;
            usb_dpram->ep_ctrl[1].out = base | 0x1C0;
            listen();
        }
        done();
    } else if (what == 0x8008) {
        answer(&configured, 1, wanted);
    } else if (what == 0x8000 || what == 0x8100 || what == 0x8200) {
        static const u8 zero[2];
        answer(zero, 2, wanted);
    } else if (what == 0x210A || what == 0x210B || what == 0x010B) {  /* idle rate, protocol, interface */
        done();
    } else if (what == 0x0201) {  /* clear halt: the endpoint starts over with DATA0 */
        if (p[4] == 0x81) in_pid = 0;
        done();
    } else {
        refuse();
    }
}

static void usb_start(void) {
    SET(resets_hw->reset) = RESETS_RESET_USBCTRL_BITS;
    unreset(RESETS_RESET_USBCTRL_BITS);
    for (volatile uint32_t *p = (volatile uint32_t *)USBCTRL_DPRAM_BASE; p < (volatile uint32_t *)(USBCTRL_DPRAM_BASE + 4096);) *p++ = 0;
    usb_hw->muxing = USB_USB_MUXING_TO_PHY_BITS | USB_USB_MUXING_SOFTCON_BITS;
    usb_hw->pwr = USB_USB_PWR_VBUS_DETECT_BITS | USB_USB_PWR_VBUS_DETECT_OVERRIDE_EN_BITS;
    usb_hw->main_ctrl = USB_MAIN_CTRL_CONTROLLER_EN_BITS;
    usb_hw->sie_ctrl = USB_SIE_CTRL_EP0_INT_1BUF_BITS;
    wait_us(100000);  /* long enough unplugged for the PC to notice */
    SET(usb_hw->sie_ctrl) = USB_SIE_CTRL_PULLUP_EN_BITS;
}

static void usb_poll(void) {
    uint32_t ready = usb_hw->buf_status;
    if (ready) {
        usb_hw->buf_status = ready;  /* writing a 1 clears it */
        if ((ready & 1) && address) usb_hw->dev_addr_ctrl = address;
        if (ready & 4) in_busy = 0;
        if (ready & 32) {
            copy(command, OUT_BUF, 64);
            have_command = 1;
            listen();
        }
    }
    uint32_t sie = usb_hw->sie_status;
    if (sie & USB_SIE_STATUS_BUS_RESET_BITS) {
        usb_hw->sie_status = USB_SIE_STATUS_BUS_RESET_BITS;
        address = configured = 0;
        usb_hw->dev_addr_ctrl = 0;
    }
    if (sie & USB_SIE_STATUS_SETUP_REC_BITS) {
        usb_hw->sie_status = USB_SIE_STATUS_SETUP_REC_BITS;
        setup();
    }
}

/* ---- the work ---- */
static uint32_t crc32(const volatile u8 *from, uint32_t n, u8 *blank) {
    const volatile uint32_t *p = (const volatile uint32_t *)from;  /* four bytes at a time: far quicker */
    uint32_t c = 0xFFFFFFFF, all = 0xFFFFFFFF;
    for (; n; n -= 4) {
        uint32_t v = *p++;
        all &= v;
        c ^= v;
        for (int i = 0; i < 32; i++) c = c >> 1 ^ (0xEDB88320 & -(c & 1));
    }
    *blank = all == 0xFFFFFFFF;
    return ~c;
}

static void put32(u8 *to, uint32_t v) { for (int i = 0; i < 4; i++) to[i] = v >> 8 * i; }

static void leave(int boot_mode) {
    wait_us(20000);
    CLR(usb_hw->sie_ctrl) = USB_SIE_CTRL_PULLUP_EN_BITS;  /* unplug */
    wait_us(50000);
    CLR(watchdog_hw->ctrl) = WATCHDOG_CTRL_ENABLE_BITS;
    if (boot_mode) ((void (*)(uint32_t, uint32_t))rom('U', 'B'))(0, 0);
    SET(watchdog_hw->ctrl) = WATCHDOG_CTRL_TRIGGER_BITS;
    for (;;) {}
}

int main(void) {
    guard_start();
    clocks();
    unreset(RESETS_RESET_IO_QSPI_BITS | RESETS_RESET_PADS_QSPI_BITS);
    rom_call('I', 'F');  /* connect_internal_flash */
    rom_call('E', 'X');  /* flash_exit_xip */
    rom_call('C', 'X');  /* flash_enter_cmd_xip: plain reads, any chip can do those */
    usb_start();

    uint32_t last = now(), block = 0, next = 0, parts = 0;
    for (;;) {
        guard();
        usb_poll();
        if (now() - last > IDLE_US) leave(0);
        if (!configured) { parts = 0; continue; }
        if (have_command && !in_busy) {
            u8 out[64] = {command[0]};
            have_command = 0;
            last = now();
            parts = 0;
            if (command[0] == 'I') {
                out[1] = 1;
                put32(out + 4, FLASH_SIZE);
                send(out);
            } else if (command[0] == 'S') {
                block = command[1] | command[2] << 8;
                if (block >= FLASH_SIZE / BLOCK) continue;
                out[0] = 'H'; out[2] = block; out[3] = block >> 8;
                put32(out + 8, crc32(FLASH + block * BLOCK, BLOCK, &out[4]));
                next = 0;
                parts = out[4] ? 0 : (BLOCK + DATA - 1) / DATA;
                send(out);
            } else if (command[0] == 'R' || command[0] == 'B') {
                leave(command[0] == 'B');
            }
        } else if (parts && !in_busy) {
            u8 out[64] = {'D', next, block, block >> 8};
            uint32_t at = next * DATA, n = BLOCK - at < DATA ? BLOCK - at : DATA;
            copy(out + 4, FLASH + block * BLOCK + at, n);
            next++;
            parts--;
            send(out);
        }
    }
}

void *memset(void *to, int v, unsigned int n) { for (volatile u8 *p = to; n--;) *p++ = v; return to; }
void *memcpy(void *to, const void *from, unsigned int n) { copy(to, from, n); return to; }
