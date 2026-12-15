/*
 * Black box for the IHP 64x16 SRAM macro, for synthesis and linting. Layout views come
 * from the PDK (MACROS in src/config.json); simulation uses IHP's behavioural model in
 * test/sram_model instead, so this is skipped when SIM is defined.
 * SPDX-License-Identifier: Apache-2.0
 */
`default_nettype none
`ifndef SIM
/* verilator lint_off UNDRIVEN */
/* verilator lint_off UNUSEDSIGNAL */
(* blackbox *)
module RM_IHPSG13_1P_64x16_c2 (
    input  wire        A_CLK,
    input  wire        A_MEN,
    input  wire        A_WEN,
    input  wire        A_REN,
    input  wire [5:0]  A_ADDR,
    input  wire [15:0] A_DIN,
    input  wire        A_DLY,
    output wire [15:0] A_DOUT
);
endmodule
/* verilator lint_on UNUSEDSIGNAL */
/* verilator lint_on UNDRIVEN */
`endif
