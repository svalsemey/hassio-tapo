"""Conformance replay of the device dumps of python-kasa.

python-kasa publishes the answers of hundreds of devices as JSON files in its
repository. The nightly conformance job downloads them at a pinned commit,
checks them against pinned checksums, and replays each of them through the
client and a full setup of the integration, so that a device whose answers
the integration does not expect is noticed before a user reports it.

The files are GPL data of another project: they are never written to the
repository, to a cache, to an artifact, to an issue or to a log. fetch.py
downloads and verifies them into a directory outside the checkout, convert.py
turns each of them into the description FakeDevice takes, in memory only,
replay.py runs the identification, setup, refresh, diagnostics and unload of
one of them and reduces what it saw to outcome classes and names, and
report.py writes the summary of a run and maintains the issue of the nightly
failures. expectations.py says which device families the integration
supports and what each of them must show. Nothing that leaves the replay
carries a value of a dump: only file names, outcome classes, counts, and the
names of the components and members the ledger does not know.

test_replay.py runs only when KASA_FIXTURES names the directory fetch.py
filled; the other test modules check the conformance tools themselves on
devices of our own fixtures written in the layout of the dumps.
"""
