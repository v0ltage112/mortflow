"""Start coverage in every interpreter of a coverage run (child CLIs included).

The suite exercises the product through the real command-line tools, which run
as child ``python -m ...`` processes. Coverage only sees those child processes
when every interpreter starts measuring at boot. The CI step (and the README's
local coverage command) therefore puts this folder on ``PYTHONPATH`` together
with ``COVERAGE_PROCESS_START`` pointing at ``pyproject.toml``; Python imports
``sitecustomize`` at startup and ``coverage.process_startup()`` reads the
``[tool.coverage.run]`` settings and writes this process's own parallel data
file, which ``coverage combine`` later merges.

``process_startup()`` does nothing when ``COVERAGE_PROCESS_START`` is unset, so
the hook is inert outside a coverage run. It is never on ``PYTHONPATH`` for a
normal test run or for the product itself.
"""
import coverage

coverage.process_startup()
