"""ClickHouse's own logs stay small: clickhouse/config.d/server-logs.xml.

They share the disk of the variants. The image logs at trace, to its log file and to
system.text_log, a line for each query, read and merge. Compose mounts this file and the
Google Cloud VM writes it (test_deployment_config.py); no CI job runs ClickHouse with it, so
this guard is what holds it.
"""

from __future__ import annotations

from pathlib import Path
from xml.etree import ElementTree

REPO = Path(__file__).resolve().parents[2]
TTL = "event_date + INTERVAL 30 DAY DELETE"


def test_clickhouse_logs_from_information_up_and_bounds_every_log_it_keeps() -> None:
    config = ElementTree.parse(REPO / "clickhouse" / "config.d" / "server-logs.xml").getroot()

    logger = config.find("logger")
    assert logger is not None
    # The log file and its error log rotate past 100 MB and keep 5 previous files each.
    assert (logger.findtext("level"), logger.findtext("size"), logger.findtext("count")) == ("information", "100M", "5")

    logs = {section.tag: section for section in config if section.tag.endswith("_log")}
    # Off: nothing in CoGA reads the query profiler's samples or each processor's time.
    removed = {name for name, section in logs.items() if section.get("remove") == "1"}
    assert removed == {"trace_log", "processors_profile_log"}
    # A section turns its log on, so a log is named only for its TTL or to remove it. The
    # end-to-end tests and the scale benchmark read query_log, the benchmark part_log.
    kept = {name: section for name, section in logs.items() if name not in removed}
    assert {"query_log", "part_log", "text_log"} <= set(kept)
    assert {name: section.findtext("ttl") for name, section in kept.items()} == dict.fromkeys(kept, TTL)
    assert kept["text_log"].findtext("level") == "information"
