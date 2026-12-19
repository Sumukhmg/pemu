// Pin fabric properties, for every input sequence (formal/fab.sby, unbounded):
// until the host writes a cell, the fabric is invisible (pads get exactly what the SMs and host
// drive, every cell reads 0), and it never touches the input-only GPIOs 15-19.
module fab_props (
    input wire clk, rst_n, we,
    input wire [4:0] waddr,
    input wire [21:0] wdata,
    input wire [23:0] pad_out,
    input wire [7:0] pad_oe,
    input wire [12:0] pad_in,
    input wire [3:0] strobe
);
  wire [15:0] q;
  wire [23:0] gpio_out;
  wire [7:0] gpio_oe;
  pemu_fab dut (.clk(clk), .rst_n(rst_n), .we(we), .waddr(waddr), .wdata(wdata), .pad_out(pad_out),
                .pad_oe(pad_oe), .pad_in(pad_in), .strobe(strobe), .q(q), .gpio_out(gpio_out), .gpio_oe(gpio_oe));
  reg init = 1, wrote = 0;
  always @(posedge clk) begin
    init <= 0;
    wrote <= rst_n && (wrote || we);
  end
  always @(*) begin
    if (init) assume (!rst_n);
    if (!init) begin
      assert (gpio_out[19:15] == pad_out[19:15]);
      if (!wrote) assert (gpio_out == pad_out && gpio_oe == pad_oe && q == 0);
    end
  end
endmodule
