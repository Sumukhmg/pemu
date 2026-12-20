# Makefile
# See https://docs.cocotb.org/en/stable/quickstart.html for more info

# defaults
SIM ?= icarus
FST ?= -fst # Use more efficient FST format
TOPLEVEL_LANG ?= verilog
SRC_DIR = $(PWD)/../src
PROJECT_SOURCES = project.v pemu_host.v pemu_sm.v pemu_fab.v

ifneq ($(GATES),yes)

# RTL simulation (SRAM macros use IHP's behavioural model):
SIM_BUILD				= sim_build/rtl
VERILOG_SOURCES += $(addprefix $(SRC_DIR)/,$(PROJECT_SOURCES))
SRAM_MODEL = $(PWD)/sram_model/RM_IHPSG13_1P_64x16_c2.v $(PWD)/sram_model/RM_IHPSG13_1P_core_behavioral.v
COMPILE_ARGS += -DSIM -DFUNCTIONAL
VERILOG_SOURCES += $(SRAM_MODEL)

else

# Gate level simulation:
SIM_BUILD				= sim_build/gl
VERILOG_SOURCES += $(PWD)/sram_model/RM_IHPSG13_1P_64x16_c2.v $(PWD)/sram_model/RM_IHPSG13_1P_core_behavioral.v
COMPILE_ARGS    += -DGL_TEST
COMPILE_ARGS    += -DFUNCTIONAL
COMPILE_ARGS    += -DSIM
# Cell models for the PDK in $(PDK) (ihp-sg13cmos5l or ihp-sg13g2), e.g. sg13cmos5l_stdcell.v
PDK ?= ihp-sg13cmos5l
PDK_CELL_PREFIX = $(patsubst ihp-%,%,$(PDK))
PDK_LIBS_REF = $(PDK_ROOT)/$(PDK)/libs.ref
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_io/verilog/$(PDK_CELL_PREFIX)_io.v
# Newer PDK versions ship the UDP (user-defined primitive) models in a separate file
VERILOG_SOURCES += $(wildcard $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_udp.v)
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_stdcell.v

# this gets copied in by the GDS action workflow
VERILOG_SOURCES += $(PWD)/gate_level_netlist.v

endif

# Allow sharing configuration between design and testbench via `include`:
COMPILE_ARGS 		+= -I$(SRC_DIR)

# Include the testbench sources:
VERILOG_SOURCES += $(PWD)/tb.v
TOPLEVEL = tb

# List test modules to run, separated by commas and without the .py suffix:
COCOTB_TEST_MODULES = test,test_usb,test_can,test_eth,test_board

# Single-SM lockstep vs the Python ISS:  make sm  [PROGS=n CYCLES=n SEED=n]
ifeq ($(TOPLEVEL),sm_tb)
VERILOG_SOURCES = $(SRC_DIR)/pemu_sm.v $(SRAM_MODEL) $(PWD)/sm_tb.v  # replaces the list above
SIM_BUILD = sim_build/sm
endif

# Pin fabric lockstep vs its model:  make fab
ifeq ($(TOPLEVEL),pemu_fab)
VERILOG_SOURCES = $(SRC_DIR)/pemu_fab.v
SIM_BUILD = sim_build/fab
endif

# The FPGA build's host path (fpga/jtag_host.v + spi_master.v) driving the chip:  make fpga
ifeq ($(TOPLEVEL),fpga_tb)
VERILOG_SOURCES += $(PWD)/fpga_tb.v $(PWD)/../fpga/jtag_host.v $(PWD)/../fpga/spi_master.v
SIM_BUILD = sim_build/fpga
endif

.DEFAULT_GOAL := sim
.PHONY: sm fw fab chip fpga
sm:
	$(MAKE) TOPLEVEL=sm_tb COCOTB_TEST_MODULES=test_sm sim

# Firmware (fw/*.pasm) on the SM RTL against UART/SPI/I2C peers
fw:
	$(MAKE) TOPLEVEL=sm_tb COCOTB_TEST_MODULES=test_fw sim

fab:
	$(MAKE) TOPLEVEL=pemu_fab COCOTB_TEST_MODULES=test_fab sim

# Whole chip vs the model, cycle by cycle (RTL only: reads internal state):  make chip  [PROGS=n CYCLES=n SEED=n]
chip:
	$(MAKE) COCOTB_TEST_MODULES=test_chip sim

fpga:
	$(MAKE) TOPLEVEL=fpga_tb COCOTB_TEST_MODULES=test_fpga sim

# include cocotb's make rules to take care of the simulator setup
include $(shell cocotb-config --makefiles)/Makefile.sim
