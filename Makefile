# Routing Lab as Code
#
# `make all` is the whole story: stand it up, prove it converged, break it three
# ways, tear it down. Every target is safe to run on its own.

TOPO   ?= routing-lab.clab.yml
PYTHON ?= python3

.PHONY: all deploy verify scenarios test destroy redeploy status help

help:
	@echo "make deploy     - stand up the six-node topology"
	@echo "make verify     - poll until converged, print results, write reports/converged.md"
	@echo "make scenarios  - run all three failover scenarios"
	@echo "make test       - unit tests only (no lab, no Docker)"
	@echo "make destroy    - tear the lab down"
	@echo "make all        - deploy, verify, scenarios, destroy"

all: deploy verify scenarios destroy

deploy:
	sudo containerlab deploy -t $(TOPO)

redeploy:
	sudo containerlab deploy -t $(TOPO) --reconfigure

verify:
	@mkdir -p reports
	$(PYTHON) verify/verify.py --wait 120 --report reports/converged.md

scenarios:
	$(PYTHON) scenarios/fail_link.py
	$(PYTHON) scenarios/fail_node.py
	$(PYTHON) scenarios/ebgp_failover.py

test:
	$(PYTHON) -m pytest tests/ -v

status:
	sudo containerlab inspect -t $(TOPO)

destroy:
	sudo containerlab destroy -t $(TOPO) --cleanup
