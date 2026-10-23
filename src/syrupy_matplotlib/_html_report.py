"""HTML report generation using Jinja2.

Self-contained output — no CDN dependencies.  The CSS file is copied
alongside the HTML so the report works offline and in CI artifact viewers.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import TYPE_CHECKING

from jinja2 import Environment
from jinja2 import PackageLoader

from ._reporting import RunSummary

if TYPE_CHECKING:
    from collections.abc import Callable

    from ._reporting import ResultCollector
    from ._reporting import ResultRecord


def _compute_sort_key(record: ResultRecord) -> tuple[int, str]:
    """Return a sort key that places failures first, then sorts by name.

    Args:
        record: A `ResultRecord` instance.

    Returns:
        `(priority, test_name)` tuple where failures have priority `0`.
    """
    priority = 1 if record.passed else 0
    return priority, record.test_name


def _find_images_on_disk(records: list[ResultRecord], results_dir: Path) -> set[str]:
    """Return the image paths of *records* that name a file beside the report.

    An xdist worker on another host (`--tx ssh=...`) writes its images on
    that host: its records name them, but the report, written on the
    controller, could only link them as broken images.

    Args:
        records: The records the report shows.
        results_dir: Directory the report is written to, which the records'
            relative image paths resolve against.

    Returns:
        The paths, as the records hold them, of the images found.
    """
    return {
        path
        for record in records
        for path in (record.baseline_image, record.diff_image, record.result_image)
        if path is not None and (results_dir / path).is_file()
    }


def _render(
    template_name: str,
    collector: ResultCollector,
    results_dir: Path,
    *,
    records_filter: Callable[[ResultRecord], bool] | None = None,
) -> str:
    """Render *template_name* against the collector's summary and records.

    Args:
        template_name: Jinja template filename in the package's
            ``templates/`` directory.
        collector: Accumulated test results for the session.
        results_dir: Directory the report is written to; a template that
            shows images links only those found there.
        records_filter: Optional predicate; when given, only records for
            which it returns ``True`` are rendered, and the summary is
            recomputed from that subset.

    Returns:
        Rendered HTML.
    """
    # Not `select_autoescape`: it matches template-name suffixes, and these
    # templates end in ".jinja2", so it would silently leave escaping off.
    env = Environment(
        loader=PackageLoader("syrupy_matplotlib", "templates"),
        autoescape=True,
    )
    template = env.get_template(template_name)
    if records_filter is None:
        records = sorted(collector.records, key=_compute_sort_key)
        summary = collector.compute_summary()
    else:
        filtered = [r for r in collector.records if records_filter(r)]
        records = sorted(filtered, key=_compute_sort_key)
        summary = RunSummary.compute(filtered)
    return template.render(
        summary=summary,
        records=records,
        images_on_disk=_find_images_on_disk(records, results_dir),
    )


def generate_html_report(
    collector: ResultCollector,
    results_dir: Path,
    *,
    records_filter: Callable[[ResultRecord], bool] | None = None,
) -> Path:
    """Generate `results_dir/report.html` plus `results_dir/styles.css`.

    Failures are sorted to the top of the report.  The CSS is copied from the
    package templates directory so the output is self-contained.

    Args:
        collector: Accumulated test results for the session.
        results_dir: Directory where the report files are written.
        records_filter: Optional predicate restricting the report to a
            subset of records (summary recomputed accordingly).

    Returns:
        Path to the generated `report.html` file.
    """
    results_dir.mkdir(parents=True, exist_ok=True)
    out = results_dir / "report.html"
    out.write_text(
        _render(
            "report.html.jinja2", collector, results_dir, records_filter=records_filter
        ),
        encoding="utf-8",
    )

    css_src = Path(__file__).parent / "templates" / "styles.css"
    shutil.copy2(css_src, results_dir / "styles.css")

    return out


def generate_failed_only_html_report(
    collector: ResultCollector, results_dir: Path
) -> Path:
    """Generate an HTML report containing only failed records.

    Args:
        collector: Accumulated test results for the session.
        results_dir: Directory where the report files are written.

    Returns:
        Path to the generated `report.html` file.
    """
    return generate_html_report(
        collector, results_dir, records_filter=lambda r: not r.passed
    )


def generate_basic_html_report(collector: ResultCollector, results_dir: Path) -> Path:
    """Generate `results_dir/report-basic.html` — a simple standalone table.

    No external assets are required; all styling is inlined by the template.

    Args:
        collector: Accumulated test results for the session.
        results_dir: Directory where the report file is written.

    Returns:
        Path to the generated `report-basic.html` file.
    """
    results_dir.mkdir(parents=True, exist_ok=True)
    out = results_dir / "report-basic.html"
    out.write_text(
        _render("basic.html.jinja2", collector, results_dir), encoding="utf-8"
    )
    return out
