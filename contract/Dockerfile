# Checks the registry against the cartography release it is for: `make contract`.
# Building it is the test. Upgrading cartography: README.md.
FROM ghcr.io/cartography-cncf/cartography:0.145.0@sha256:6b1e9e90a316542a15dce24ee2ade451b53f65a96941e78ceafc7de736313e63

COPY src/seizu_cartography_worker_plugin/*.py /opt/plugin/seizu_cartography_worker_plugin/
RUN PYTHONPATH=/opt/plugin PYTHONDONTWRITEBYTECODE=1 python -m seizu_cartography_worker_plugin.contract_check
