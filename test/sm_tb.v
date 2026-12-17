`default_nettype none
`timescale 1ns / 1ps

// Single-SM harness for lockstep tests: holds the shared pad and IRQ registers
// exactly like pemu.Chip. Config is a flat set of regs driven by cocotb.
module sm_tb ();
  initial begin
    $dumpfile("sm_tb.fst");
    $dumpvars(0, sm_tb);
  end

  reg clk = 0, rst_n = 0, en = 1;
  reg imem_we = 0;
  reg [5:0] imem_addr = 0;
  reg [15:0] imem_wdata = 0;
  reg [15:0] clkdiv = 1;
  reg [4:0] out_base = 0, out_count = 1, set_base = 0, side_base = 0, in_base = 0, jmp_pin = 0;
  reg [2:0] set_count = 1;
  reg [1:0] side_set = 0;
  reg side_pindirs = 0;
  reg [23:0] out_init = 0, oe_init = 0;  // host pad registers, loaded at reset
  reg in_shift_right = 1, out_shift_right = 1, autopush = 0, autopull = 0;
  reg [5:0] push_thresh = 32, pull_thresh = 32;
  reg [5:0] wrap_bottom = 0, wrap_top = 63;
  reg [5:0] crc_width = 1;
  reg [31:0] crc_poly = 0, crc_init = 0;
  reg crc_reflect = 0;
  reg [1:0] crc_tap = 0, stuff_mode = 0;
  reg [3:0] stuff_n = 0;
  reg [2:0] stuff_pad = 0;
  reg [23:0] ext = 0;
  reg [15:0] fab = 0;
  reg tx_push = 0, rx_pop = 0;
  reg [31:0] tx_data = 0;

  reg [23:0] out = 0, oe = 0;
  reg [7:0] irq = 0;
  wire [23:0] pin_in = out & oe | ext & ~oe;
  wire [23:0] out_wmask, out_wdata, oe_wmask, oe_wdata;
  wire strobe;
  wire [7:0] irq_set, irq_clr;
  wire [2:0] tx_level, rx_level;
  wire [31:0] rx_data;

  always @(posedge clk) if (!rst_n) begin
    out <= out_init; oe <= oe_init; irq <= 0;
  end else begin
    out <= out & ~out_wmask | out_wdata;
    oe  <= oe & ~oe_wmask | oe_wdata;
    irq <= irq & ~irq_clr | irq_set;
  end

  pemu_sm sm (.irq_in(irq), .*);
endmodule
