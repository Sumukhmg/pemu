// Host SPI port, bounded proof (formal/host.sby): a mode-0 controller at the fastest documented
// SCK (clk/8) sends two back-to-back 5-byte transfers with CS_n held low. Command, data and the
// register value are free (anyconst). Each write must strobe wr_en exactly once with the right
// addr/wdata; each read must strobe rd_en once and shift rdata out on MISO, MSB first.
module host_props (input wire clk);
  (* anyconst *) reg [7:0]  cmd0, cmd1;
  (* anyconst *) reg [31:0] dat0, dat1, rval;

  reg [9:0] t = 0;
  always @(posedge clk) if (t != 10'h3ff) t <= t + 1;
  localparam T0 = 4;                         // CS_n falls, first bit starts
  wire [9:0] tt  = t - T0;
  wire       act = t >= T0 && tt < 80 * 8;   // 80 bits = two transfers
  wire [6:0] bitn = tt[9:3];                 // which bit is on the wire
  wire [5:0] bi = bitn < 40 ? bitn : bitn - 40;
  wire [39:0] frame = bitn < 40 ? {cmd0, dat0} : {cmd1, dat1};
  wire sck  = act && tt[2];                  // 4 clk low, 4 clk high
  wire mosi = act && frame[39 - bi];
  wire cs_n = !act;

  wire miso, wr_en, rd_en;
  wire [6:0] addr;
  wire [31:0] wdata;
  pemu_host dut (.clk(clk), .rst_n(t > 1), .sck_in(sck), .cs_n_in(cs_n), .mosi_in(mosi),
                 .miso(miso), .wr_en(wr_en), .rd_en(rd_en), .addr(addr), .wdata(wdata), .rdata(rval));

  // what the chip did, per transfer (transfer 1 starts at bit 40)
  wire which = t >= T0 + 40 * 8 + 6;       // strobes lag the wire by the synchronizer
  wire [7:0]  cmd = which ? cmd1 : cmd0;
  wire [31:0] dat = which ? dat1 : dat0;
  reg [1:0] nwr [0:1], nrd [0:1];
  reg [31:0] got [0:1];
  initial begin nwr[0] = 0; nwr[1] = 0; nrd[0] = 0; nrd[1] = 0; end
  wire sample = act && tt[2:0] == 3'd4;      // controller samples MISO on the SCK rise
  always @(posedge clk) begin
    // strobes have no reset, so count only once the controller has started
    if (wr_en && t > T0) nwr[which] <= nwr[which] + 1;
    if (rd_en && t > T0) nrd[which] <= nrd[which] + 1;
    if (sample && bi >= 8) got[bitn >= 40] <= {got[bitn >= 40][30:0], miso};
  end

  always @(*) if (t > T0) begin
    if (wr_en) assert (!cmd[7] && addr == cmd[6:0] && wdata == dat);
    if (rd_en) assert (cmd[7] && addr == cmd[6:0]);
  end
  localparam TEND = T0 + 80 * 8 + 6;         // last write strobe lands a few clk after the last rise
  always @(*) if (t == TEND) begin : done
    integer k;
    for (k = 0; k < 2; k = k + 1) begin
      assert (nwr[k] == !(k ? cmd1[7] : cmd0[7]));
      assert (nrd[k] == (k ? cmd1[7] : cmd0[7]));
      if (k ? cmd1[7] : cmd0[7]) assert (got[k] == rval);
    end
  end
endmodule
