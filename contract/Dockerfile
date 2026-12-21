# Checks the registry against the cartography release it is for: `make contract`.
# Building it is the test. Upgrading cartography: README.md.
FROM ghcr.io/cartography-cncf/cartography:0.146.0@sha256:1ca56ec5fad0584b4d40fcbf13bd8b8361004b8cc533d90f7d7e16ce50f17b57

COPY src/seizu_cartography_worker_plugin/*.py /opt/plugin/seizu_cartography_worker_plugin/
RUN PYTHONPATH=/opt/plugin PYTHONDONTWRITEBYTECODE=1 python -m seizu_cartography_worker_plugin.contract_check
