/*
 * pemu state machine: one core. Semantics are defined by tools/pemu.py (class SM);
 * test/test_sm.py runs both in lockstep on random programs.
 * SPDX-License-Identifier: Apache-2.0
 */
`default_nettype none

module pemu_sm (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        en,
    // instruction memory write port (host)
    input  wire        imem_we,
    input  wire [5:0]  imem_addr,                 // write only while the SM is disabled/in reset
    input  wire [15:0] imem_wdata,
    // config (host registers live outside)
    input  wire [15:0] clkdiv,
    input  wire [4:0]  out_base, out_count,  // bases and counts must be <= 23 / <= 24
    input  wire [4:0]  set_base,
    input  wire [2:0]  set_count,
    input  wire [4:0]  side_base,
    input  wire [1:0]  side_set,
    input  wire        side_pindirs,              // side-set drives OE instead of value
    input  wire [4:0]  in_base, jmp_pin,
    input  wire        in_shift_right, out_shift_right, autopush, autopull,
    input  wire [5:0]  push_thresh, pull_thresh,  // 1..32
    input  wire [5:0]  wrap_bottom, wrap_top,
    input  wire [5:0]  crc_width,                 // 1..32
    input  wire [31:0] crc_poly, crc_init,
    input  wire        crc_reflect,
    input  wire [1:0]  crc_tap,                   // 0 off, 1 out pins, 2 in pins
    input  wire [1:0]  stuff_mode,                // 0 off, 1 ones, 2 any
    input  wire [3:0]  stuff_n,
    input  wire [2:0]  stuff_pad,                 // extra SM cycles in a stuffed slot (loop overhead)
    // pins (pin_in = pad values registered at cycle start)
    input  wire [23:0] pin_in,
    output reg  [23:0] out_wmask, out_wdata, oe_wmask, oe_wdata,
    input  wire [15:0] fab,                       // pin fabric cell outputs
    output reg         strobe,                    // one clock per `out pins` / `in pins`, aligned with the pads
    // shared IRQ flags
    input  wire [7:0]  irq_in,
    output reg  [7:0]  irq_set, irq_clr,
    // host FIFO ports
    input  wire        tx_push,
    input  wire [31:0] tx_data,
    output wire [2:0]  tx_level,
    input  wire        rx_pop,
    output wire [31:0] rx_data,
    output wire [2:0]  rx_level
);

  // ------------------------------------------------------------ helpers
  function [23:0] rotl24(input [23:0] v, input [4:0] b);
    reg [47:0] t;
    begin t = {v, v} << b; rotl24 = t[47:24]; end
  endfunction

  function [23:0] rotr24(input [23:0] v, input [4:0] b);
    reg [47:0] t;
    begin t = {v, v} >> b; rotr24 = t[23:0]; end
  endfunction

  function [4:0] mod24(input [5:0] s);
    reg [5:0] r;
    begin r = s >= 48 ? s - 6'd48 : s >= 24 ? s - 6'd24 : s; mod24 = r[4:0]; end
  endfunction

  function [31:0] mask32(input [5:0] n);  // n in 0..32
    mask32 = n == 0 ? 32'd0 : 32'hffffffff >> (6'd32 - n);
  endfunction

  function [23:0] mask24(input [5:0] n);  // n in 0..24
    mask24 = n == 0 ? 24'd0 : 24'hffffff >> (6'd24 - n);
  endfunction

  function [31:0] bitrev32(input [31:0] v);
    integer i;
    for (i = 0; i < 32; i = i + 1) bitrev32[i] = v[31-i];
  endfunction

  function [5:0] sat32(input [6:0] v);
    sat32 = v > 32 ? 6'd32 : v[5:0];
  endfunction

  // ------------------------------------------------------------ state
  reg [5:0]  pc;
  reg [4:0]  delay;
  reg [31:0] x, y, isr, osr, crc;
  reg [5:0]  isr_cnt, osr_cnt;
  reg [15:0] t, div;
  reg        waiting, t_active, tmo, run_bit;
  reg [3:0]  run_len;

  reg [31:0] txq [0:3];
  reg [31:0] rxq [0:3];
  reg [1:0]  tx_rd, tx_wr, rx_rd, rx_wr;
  reg [2:0]  tx_lvl, rx_lvl;
  assign tx_level = tx_lvl;
  assign rx_level = rx_lvl;
  assign rx_data  = rxq[rx_rd];
  wire [31:0] tx_head = txq[tx_rd];

  // ------------------------------------------------------------ decode
  // Instruction memory: IHP 64x16 SRAM macro, synchronous read. It is addressed with
  // the *next* PC so the word for `pc` is on A_DOUT during the cycle it executes.
  wire [15:0] ins;
  reg  [5:0]  n_pc;
  RM_IHPSG13_1P_64x16_c2 imem (
      .A_CLK(clk), .A_MEN(1'b1), .A_WEN(imem_we), .A_REN(~imem_we),
      .A_ADDR(imem_we ? imem_addr : rst_n ? n_pc : 6'd0),
      .A_DIN(imem_wdata), .A_DLY(1'b1), .A_DOUT(ins)
  );
  wire [2:0]  op   = ins[15:13];
  wire [4:0]  ds   = ins[12:8];
  wire [7:0]  arg  = ins[7:0];
  wire [4:0]  dly  = ds & (5'h1f >> side_set);
  wire [4:0]  sval = ds >> (3'd5 - side_set);
  wire [5:0]  n    = arg[4:0] == 0 ? 6'd32 : {1'b0, arg[4:0]};
  wire        tick  = ({1'b0, div} + 17'd1) >= {1'b0, clkdiv};
  wire        issue = en && tick && delay == 0;
  wire [5:0]  next_pc = pc == wrap_top ? wrap_bottom : pc + 6'd1;

  wire [31:0] pins32 = {8'd0, rotr24(pin_in, in_base)};

  wire stuff_due = stuff_mode != 0 && run_len >= stuff_n && (stuff_mode == 2 || run_bit);

  wire [31:0] crc_mask = crc_width == 0 ? 32'd0 : 32'hffffffff >> (6'd32 - crc_width);

  // bit-stuff run tracker: {run_bit, run_len} after seeing bit v
  function [4:0] run_next(input v, input rb, input [3:0] rl);
    run_next = {v, v == rb ? (rl == 15 ? 4'd15 : rl + 4'd1) : 4'd1};
  endfunction

  // sources
  reg [31:0] in_src, mov_src;
  always @(*) begin
    case (arg[7:5])
      3'd0: in_src = pins32;
      3'd1: in_src = x;
      3'd2: in_src = y;
      3'd4: in_src = {16'd0, fab};
      3'd5: in_src = crc;
      3'd6: in_src = isr;
      3'd7: in_src = osr;
      default: in_src = 0;  // null
    endcase
    case (arg[2:0])
      3'd0: mov_src = pins32;
      3'd1: mov_src = x;
      3'd2: mov_src = y;
      3'd4: mov_src = crc;
      3'd5: mov_src = {18'd0, isr_cnt, 1'b0, rx_lvl, tx_lvl, stuff_due};
      3'd6: mov_src = isr;
      3'd7: mov_src = osr;
      default: mov_src = 0;
    endcase
  end

  // One 64-bit funnel shifter serves IN and OUT (never both in a cycle). Every case is
  // a right shift of {hi, lo}; left shifts use amount 32 - n:
  //   IN  right: {in_m, isr} >> n        -> lo word = new ISR
  //   IN  left : {isr, 0} >> (32 - n)    -> lo word = isr << n, then | in_m
  //   OUT right: {osr, 0} >> n           -> hi word = new OSR, data = osr & mask
  //   OUT left : {osr, 0} >> (32 - n)    -> hi word = data,   lo word = new OSR
  wire        need_pull = autopull && osr_cnt >= pull_thresh;
  wire [31:0] osr_s = need_pull ? tx_head : osr;
  wire [5:0]  cnt_s = need_pull ? 6'd0 : osr_cnt;
  wire [31:0] nmask = mask32(n);
  wire [31:0] in_m = in_src & nmask;
  wire        is_in = op == 3'd2;
  wire        sh_right = is_in ? in_shift_right : out_shift_right;
  wire [63:0] sh_in = is_in ? (in_shift_right ? {in_m, isr} : {isr, 32'd0}) : {osr_s, 32'd0};
  wire [63:0] sh = sh_in >> (sh_right ? n : 6'd32 - n);
  wire [31:0] isr_shifted = in_shift_right ? sh[31:0] : sh[31:0] | in_m;
  wire [5:0]  isr_cnt_n = sat32({1'b0, isr_cnt} + {1'b0, n});
  wire        ap = autopush && ({1'b0, isr_cnt} + {1'b0, n}) >= {1'b0, push_thresh};
  wire [31:0] out_data = out_shift_right ? osr_s & nmask : sh[63:32];
  wire [31:0] osr_shifted = out_shift_right ? sh[63:32] : sh[31:0];
  wire [5:0]  osr_cnt_n = sat32({1'b0, cnt_s} + {1'b0, n});

  // CRC snoop: one bit per `in pins, 1` (tap=in) or `out pins, 1` (tap=out)
  wire        crc_b    = op == 3'd2 ? in_src[0] : out_data[0];
  wire [4:0]  crc_hi   = crc_width[4:0] - 5'd1;  // width 32 -> bit 31
  wire        crc_top  = crc[crc_hi];
  wire [31:0] crc_next = crc_reflect
      ? (crc >> 1) ^ ((crc[0] ^ crc_b) ? crc_poly : 32'd0)  // reflected: poly pre-reversed by host
      : ((crc << 1) & crc_mask) ^ ((crc_top ^ crc_b) ? crc_poly : 32'd0);


  // ------------------------------------------------------------ execute
  localparam ADV = 2'd0, STALL = 2'd1, REEXEC = 2'd2, JUMP = 2'd3;

  reg [1:0]  res;
  reg [5:0]  target;
  reg [4:0]  n_delay;
  reg [31:0] n_x, n_y, n_isr, n_osr, n_crc;
  reg [5:0]  n_isr_cnt, n_osr_cnt;
  reg [15:0] n_t;
  reg        n_waiting, n_t_active, n_tmo, n_run_bit;
  reg [3:0]  n_run_len;
  reg        tx_pop, rx_push;
  reg [31:0] rx_push_data;
  // pin write request from the instruction: count bits of val at base, to OUT or OE
  reg        pw_en, pw_oe;
  reg [4:0]  pw_base, pw_cnt;
  reg [23:0] pw_val;
  reg        met, t_act, jtake, b, stb;
  reg [4:0]  wcnt;
  reg [31:0] mov_v;


  always @(*) begin
    n_pc = pc; n_delay = delay; n_x = x; n_y = y; n_isr = isr; n_osr = osr; n_crc = crc;
    n_isr_cnt = isr_cnt; n_osr_cnt = osr_cnt; n_t = t; n_waiting = waiting;
    n_t_active = t_active; n_tmo = tmo; n_run_bit = run_bit; n_run_len = run_len;
    tx_pop = 0; rx_push = 0; rx_push_data = isr; irq_set = 0; irq_clr = 0;
    pw_en = 0; pw_oe = 0; pw_base = out_base; pw_cnt = 0; pw_val = 0;
    res = ADV; target = 0; met = 0; t_act = 0; jtake = 0; b = 0; stb = 0; wcnt = 0; mov_v = 0;

    if (en && tick && delay != 0) n_delay = delay - 5'd1;

    if (issue) begin
      case (op)
        3'd0: begin  // jmp
          case (arg[7:5])
            3'd0: jtake = 1;
            3'd1: jtake = x == 0;
            3'd2: begin jtake = x != 0; n_x = x - 1; end
            3'd3: jtake = y == 0;
            3'd4: begin jtake = y != 0; n_y = y - 1; end
            3'd5: jtake = x != y;
            3'd6: jtake = pin_in[jmp_pin];
            3'd7: begin jtake = tmo; n_tmo = 0; end
          endcase
          if (jtake) begin res = JUMP; target = {pc[5], arg[4:0]}; end  // within the 32-word page
        end

        3'd1: begin  // wait
          case (arg[6:5])
            2'd0: met = pin_in[mod24({1'b0, in_base} + {1'b0, arg[4:0]})] == arg[7];
            2'd1: met = (arg[4:0] < 24 ? pin_in[arg[4:0]] : 1'b0) == arg[7];
            2'd2: met = irq_in[arg[2:0]] == arg[7];
            default: met = fab[arg[3:0]] == arg[7];
          endcase
          if (arg[6:5] == 2'd2 && met && arg[7]) irq_clr[arg[2:0]] = 1;
          t_act = waiting ? t_active : t != 0;
          if (!met && t_act) begin
            n_t = t - 1;
            if (t == 1) begin met = 1; n_tmo = 1; end
          end
          n_t_active = t_act;
          if (met) n_waiting = 0;
          else begin n_waiting = 1; res = STALL; end
        end

        3'd2: begin  // in
          stb = arg[7:5] == 0 && !(ap && rx_lvl == 4);
          if (ap && rx_lvl == 4) res = STALL;
          else if (arg[7:5] == 0 && n == 1 && stuff_due) {n_run_bit, n_run_len} = run_next(in_src[0], run_bit, run_len);
          else begin
            if (arg[7:5] == 0 && n == 1) begin
              {n_run_bit, n_run_len} = run_next(in_src[0], run_bit, run_len);
              if (crc_tap == 2) n_crc = crc_next;
            end
            if (ap) begin
              rx_push = 1; rx_push_data = isr_shifted; n_isr = 0; n_isr_cnt = 0;
            end else begin
              n_isr = isr_shifted; n_isr_cnt = isr_cnt_n;
            end
          end
        end

        3'd3: begin  // out
          if (arg[7:5] == 0 && n == 1 && stuff_due) begin
            b = ~run_bit;
            stb = 1; pw_en = 1; pw_cnt = 1; pw_val = {23'd0, b};
            {n_run_bit, n_run_len} = run_next(b, run_bit, run_len);
            res = REEXEC;
          end else if (need_pull && tx_lvl == 0) res = STALL;
          else begin
            tx_pop = need_pull;
            n_osr = osr_shifted; n_osr_cnt = osr_cnt_n;
            wcnt = n < {1'b0, out_count} ? n[4:0] : out_count;
            case (arg[7:5])
              3'd0: begin
                stb = 1; pw_en = 1; pw_cnt = wcnt; pw_val = out_data[23:0];
                if (n == 1) begin
                  {n_run_bit, n_run_len} = run_next(out_data[0], run_bit, run_len);
                  if (crc_tap == 1) n_crc = crc_next;
                end
              end
              3'd1: n_x = out_data;
              3'd2: n_y = out_data;
              3'd4: begin
                pw_en = 1; pw_oe = 1; pw_cnt = wcnt; pw_val = out_data[23:0];
              end
              3'd5: begin res = JUMP; target = out_data[5:0]; end
              3'd6: begin n_isr = out_data; n_isr_cnt = n; end
              default: ;  // null
            endcase
          end
        end

        3'd4: begin  // push / pull
          if (arg[7]) begin
            if (arg[6] && osr_cnt < pull_thresh) ;
            else if (tx_lvl != 0) begin n_osr = tx_head; tx_pop = 1; n_osr_cnt = 0; end
            else if (arg[5]) res = STALL;
            else begin n_osr = x; n_osr_cnt = 0; end
          end else begin
            if (arg[6] && isr_cnt < push_thresh) ;
            else if (rx_lvl == 4 && arg[5]) res = STALL;
            else begin
              rx_push = rx_lvl != 4; n_isr = 0; n_isr_cnt = 0;
            end
          end
        end

        3'd5: begin  // mov
          case (arg[4:3])
            2'd1: mov_v = ~mov_src;
            2'd2: mov_v = bitrev32(mov_src);
            default: mov_v = mov_src;
          endcase
          case (arg[7:5])
            3'd0: begin
              pw_en = 1; pw_cnt = out_count; pw_val = mov_v[23:0];
            end
            3'd1: n_x = mov_v;
            3'd2: n_y = mov_v;
            3'd3: n_t = mov_v[15:0];
            3'd4: n_crc = mov_v & crc_mask;
            3'd5: begin res = JUMP; target = mov_v[5:0]; end
            3'd6: begin n_isr = mov_v; n_isr_cnt = 0; end
            3'd7: begin n_osr = mov_v; n_osr_cnt = 0; end
            default: ;
          endcase
        end

        3'd6: begin  // irq
          if (arg[6]) irq_clr[arg[2:0]] = 1;
          else if (!waiting) begin
            irq_set[arg[2:0]] = 1;
            if (arg[5]) begin n_waiting = 1; res = STALL; end
          end else if (irq_in[arg[2:0]]) res = STALL;
          else n_waiting = 0;
        end

        3'd7: begin  // set
          case (arg[7:5])
            3'd0: begin
              pw_en = 1; pw_base = set_base; pw_cnt = {2'd0, set_count}; pw_val = {19'd0, arg[4:0]};
            end
            3'd1: n_x = {27'd0, arg[4:0]};
            3'd2: n_y = {27'd0, arg[4:0]};
            3'd3: begin
              pw_en = 1; pw_oe = 1; pw_base = set_base; pw_cnt = {2'd0, set_count}; pw_val = {19'd0, arg[4:0]};
            end
            default: ;
          endcase
        end
      endcase

      case (res)
        ADV:    begin n_pc = next_pc; n_delay = dly; end
        JUMP:   begin n_pc = target;  n_delay = dly; end
        REEXEC: n_delay = dly + {2'd0, stuff_pad};
        default: ;
      endcase
    end
  end

  // Pin write requests are registered here, so SRAM access + decode + shift and rotate +
  // four-way pad merge are separate cycles. Every pin write lands one cycle later.
  reg        side_en_q, pw_en_q, pw_oe_q, stb_q;
  reg [1:0]  sval_q;
  reg [4:0]  pw_base_q, pw_cnt_q;
  reg [23:0] pw_val_q;
  always @(posedge clk) begin
    side_en_q <= rst_n && issue && side_set != 0;
    pw_en_q   <= rst_n && pw_en;
    stb_q     <= rst_n && stb;
    strobe    <= rst_n && stb_q;
    sval_q <= sval[1:0]; pw_oe_q <= pw_oe; pw_base_q <= pw_base; pw_cnt_q <= pw_cnt; pw_val_q <= pw_val;
  end

  // side-set first, instruction pin writes override
  wire [23:0] side_mask = side_en_q ? rotl24(mask24({4'd0, side_set}), side_base) : 24'd0;
  wire [23:0] side_data = rotl24({22'd0, sval_q}, side_base) & side_mask;
  // one shared rotator for every instruction pin write
  wire [23:0] pw_mask = pw_en_q ? rotl24(mask24({1'b0, pw_cnt_q}), pw_base_q) : 24'd0;
  wire [23:0] pw_data = rotl24(pw_val_q, pw_base_q) & pw_mask;
  wire [23:0] op_mask = pw_oe_q ? 24'd0 : pw_mask, op_data = pw_oe_q ? 24'd0 : pw_data;
  wire [23:0] op_oe_mask = pw_oe_q ? pw_mask : 24'd0, op_oe_data = pw_oe_q ? pw_data : 24'd0;
  always @(*) begin
    out_wmask = op_mask;
    out_wdata = op_data;
    oe_wmask  = op_oe_mask;
    oe_wdata  = op_oe_data;
    if (side_pindirs) begin
      oe_wmask = op_oe_mask | side_mask;
      oe_wdata = op_oe_data | (side_data & ~op_oe_mask);
    end else begin
      out_wmask = op_mask | side_mask;
      out_wdata = op_data | (side_data & ~op_mask);
    end
  end

  // ------------------------------------------------------------ registers
  wire tx_in_ok = tx_push && tx_lvl != 4;
  wire rx_out_ok = rx_pop && rx_lvl != 0;

  always @(posedge clk) begin
    if (!rst_n) begin
      pc <= 0; delay <= 0; x <= 0; y <= 0; isr <= 0; osr <= 0; crc <= crc_init;
      isr_cnt <= 0; osr_cnt <= 6'd32; t <= 0; div <= 0;
      waiting <= 0; t_active <= 0; tmo <= 0; run_bit <= 0; run_len <= 0;
      tx_rd <= 0; tx_wr <= 0; tx_lvl <= 0; rx_rd <= 0; rx_wr <= 0; rx_lvl <= 0;
    end else begin
      if (en) div <= tick ? 16'd0 : div + 16'd1;
      pc <= n_pc; delay <= n_delay; x <= n_x; y <= n_y; isr <= n_isr; osr <= n_osr;
      crc <= n_crc; isr_cnt <= n_isr_cnt; osr_cnt <= n_osr_cnt; t <= n_t;
      waiting <= n_waiting; t_active <= n_t_active; tmo <= n_tmo;
      run_bit <= n_run_bit; run_len <= n_run_len;

      if (tx_in_ok) begin txq[tx_wr] <= tx_data; tx_wr <= tx_wr + 2'd1; end
      if (tx_pop) tx_rd <= tx_rd + 2'd1;
      tx_lvl <= tx_lvl + {2'd0, tx_in_ok} - {2'd0, tx_pop};

      if (rx_push) begin rxq[rx_wr] <= rx_push_data; rx_wr <= rx_wr + 2'd1; end
      if (rx_out_ok) rx_rd <= rx_rd + 2'd1;
      rx_lvl <= rx_lvl + {2'd0, rx_push} - {2'd0, rx_out_ok};
    end
  end

`ifdef FORMAL
  // Proved for every program (formal/sm.sby: the instruction memory output is unconstrained)
  // and every host behaviour: FIFOs never over- or underflow, the shift counters stay in range,
  // and the TX FIFO hands the SM words in the order the host pushed them.
  reg init = 1;
  always @(posedge clk) init <= 0;
  always @(*) if (init) assume (!rst_n);
  always @(*) begin
    assume (push_thresh >= 1 && push_thresh <= 32 && pull_thresh >= 1 && pull_thresh <= 32);
    assume (crc_width >= 1 && crc_width <= 32);
    assume (out_base <= 23 && set_base <= 23 && side_base <= 23 && in_base <= 23 && jmp_pin <= 23);
    assume (out_count <= 24 && set_count <= 5);
  end
  always @(*) if (!init && rst_n) begin
    assert (tx_lvl <= 4 && rx_lvl <= 4);
    assert (tx_lvl[1:0] == tx_wr - tx_rd && rx_lvl[1:0] == rx_wr - rx_rd);
    assert (isr_cnt <= 32 && osr_cnt <= 32);
    if (tx_pop) assert (tx_lvl != 0);
    if (rx_push) assert (rx_lvl != 4 || rx_out_ok);
  end
  // order: the k-th word accepted into the TX FIFO is the k-th word the SM takes out
  (* anyconst *) reg [3:0] k;
  reg [4:0] n_in, n_out;
  reg [31:0] kword;
  always @(posedge clk)
    if (!rst_n) begin n_in <= 0; n_out <= 0; end
    else begin
      if (tx_in_ok && n_in != 31) begin n_in <= n_in + 5'd1; if (n_in == k) kword <= tx_data; end
      if (tx_pop && n_out != 31) n_out <= n_out + 5'd1;
    end
  wire [4:0] kpos = {1'b0, k} - n_out;
  always @(*) if (!init && rst_n && n_in != 31 && n_out != 31) begin
    assert (n_in - n_out == {2'd0, tx_lvl});
    if (n_out <= k && k < n_in) assert (txq[tx_rd + kpos[1:0]] == kword);
    if (tx_pop && n_out == k) assert (tx_head == kword);
  end
`endif
endmodule
