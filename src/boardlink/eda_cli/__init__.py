"""JLCEDA / EasyEDA Pro CLI bridge for annotations and screenshots (Milestone M5)."""

from boardlink.eda_cli.bridge import (
    EdaCliBridge,
    EdaCliError,
    find_eda_cli,
    to_posix_path,
)
from boardlink.eda_cli.writeback import (
    ALLOWED_WRITEBACK_VERDICTS,
    BOARDLINK_TEXT_PREFIX,
    DEFAULT_ANNOTATION_COLOR,
    SEVERITY_COLOR_MAP,
    TargetPageInfo,
    WritebackAddition,
    WritebackProjectPlan,
    WritebackRemoval,
    color_for_severity,
    execute_writeback,
    filter_writeback_findings,
    prepare_project_copy,
    render_writeback_js,
)

__all__ = [
    "ALLOWED_WRITEBACK_VERDICTS",
    "BOARDLINK_TEXT_PREFIX",
    "DEFAULT_ANNOTATION_COLOR",
    "SEVERITY_COLOR_MAP",
    "EdaCliBridge",
    "EdaCliError",
    "TargetPageInfo",
    "WritebackAddition",
    "WritebackProjectPlan",
    "WritebackRemoval",
    "color_for_severity",
    "execute_writeback",
    "filter_writeback_findings",
    "find_eda_cli",
    "prepare_project_copy",
    "render_writeback_js",
    "to_posix_path",
]
