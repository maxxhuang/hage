"""The public API of an adapter extension: an extension that registers a coding agent.

An adapter extension imports `hage.extension_api` and this module, nothing else of hage. It
subclasses `AgentAdapter`, registers it in `register(hage)` with
`hage.agents.register(adapter, order=n)`, and declares its doctor checks with
`hage.doctor.declare`. A change here is an API change, as in `hage.extension_api`.

What is here: the adapter contract, the model catalog, the process helpers (PID and start time), the normalized update vocabulary and
the generic transcript readers, the handoff record helpers, the ACP client, the omp/pi
agent-extension installer (`ExtensionHook`), the helpers of an agent hook's files, the hage skill
(`AgentSkill`), the subagent and background-job readers, the doctor helpers, and the schedule time helpers
(`hage.schedule_time`: cron, zones and units, shared with the core's agent schedules).
"""

from __future__ import annotations

from acp import PROTOCOL_VERSION as ACP_PROTOCOL_VERSION
from acp.schema import TextContentBlock

from .adapters.acp_client import (
    CLIENT_CAPABILITIES,
    CLIENT_INFO,
    AcpClient,
    Intercept,
    acp_error_text,
    spawn,
)
from .adapters.base import (
    AgentAdapter,
    AgentSession,
    AskSurface,
    Capabilities,
    Cursor,
    Discovered,
    Ending,
    ForkSource,
    Gate,
    HookCall,
    HookPart,
    OperationUnavailable,
    Origin,
    PaneStart,
    PermissionGate,
    Presence,
    ProcessHandle,
    ProcessSignature,
    ReadResult,
    SpawnedProcess,
    SteerResult,
    UnsupportedOperation,
    UpdateSink,
    config_flags,
    conversation_on_disk,
    flag_value,
    in_folder,
    names_below,
    read_only,
    steer_result_of,
)
from .adapters.extension_hook import (
    QUESTION_EVENT,
    TURN_END_EVENT,
    ExtensionHook,
    ExtensionHookPart,
    created_env,
    installed_socket,
    question_call,
    standing_env,
)
from .adapters.extension_hook import QUESTION_TOOL as HAGE_QUESTION_TOOL
from .adapters.files import FileSource
from .adapters.hook_files import (
    STARTED_ENV,
    HookFileKind,
    InstallWrite,
    backup,
    copy_shim,
    read_json,
    shim_current,
    write_json,
)
from .adapters.models import (
    CatalogModel,
    ModelCatalog,
    ModelsSeen,
    ReportedModel,
    SessionModels,
    list_output,
    newest_reported,
    newest_reported_in,
    reported_update,
    session_catalog,
)
from .adapters.pi_family import (
    omp_identity,
    omp_updates,
    pi_family_records,
    pi_family_reported_model,
    session_header_version,
)
from .adapters.pi_family_skills import skill_uses as pi_family_skill_uses
from .adapters.plan_progress import checklist, plan_progress
from .adapters.processes import PS_TIMEOUT as PROCESS_LIST_TIMEOUT
from .adapters.processes import (
    Proc,
    ProcessKey,
    descendants_of,
    end_processes,
    process_table,
    still_running,
)
from .adapters.processes import read_record as read_process_record
from .adapters.processes import write_record as write_process_record
from .adapters.records import (
    NOT_SAID,
    Entry,
    Item,
    active_branch,
    assistant_items,
    blocks,
    call_text,
    text_of,
)
from .adapters.skill_uses import Uses, in_time_order, is_skill_file, named, with_subagents
from .adapters.subagent_steps import (
    STEP_LENGTH,
    Folded,
    by_stat,
    call_arguments,
    described,
    first_time,
    head_and_tail,
    job_row,
    levels,
    one_line,
    stamp,
    subagent_jobs,
    titled,
)
from .adapters.transcripts import (
    EFFECTS,
    FETCH,
    OTHER,
    PROVENANCE,
    READ,
    REMOTE_STUB,
    RUN,
    SEARCH,
    TURN_END_REASONS,
    WRITES,
    Effect,
    compaction_update,
    effect_of,
    head_records,
    in_flight,
    last_wrote,
    lines_backwards,
    newest_records,
    part,
    raw_output_of,
    read_records,
    said_update,
    text_update,
    title_update,
    turn_end_update,
    whole,
)
from .agent_schedules import view as agent_schedule_view
from .agent_skill import AgentSkill
from .autofix import AutoFix, hook_fix, npm_fix, npm_global
from .discovery import is_alive, processes
from .ids import new_request_id
from .inference import NO_SESSION_PERSISTENCE
from .paths import Paths, default_home, is_default_home
from .preflight import (
    FORMAT_FIX,
    FORMAT_LOSS,
    LIVE_DELIVERY_LOSS,
    PROBE_TIMEOUT,
    QUESTION_LOSS,
    STANDING_LOSS,
    TERMINAL_STANDING_LOSS,
    Check,
    Feature,
    Fix,
    Found,
    agent_skill,
    binary,
    channel,
    dead_hooks,
    diagnose_feature,
    extension_loaded,
    first_json_record,
    folder,
    format_marker,
    hook,
    hook_off,
    needs,
    newest_file,
    not_found,
    terminal_standing,
    version_in,
)
from .schedule_time import (
    DAY,
    MINUTE,
    UNIT_SECONDS,
    WEEK,
    cron_fire_times,
    local_zone,
    parse_cron,
    span,
    wall_time,
    zone_name,
)

__all__ = [
    # the contract
    "AgentAdapter",
    "AgentSession",
    "AskSurface",
    "Capabilities",
    "Cursor",
    "Discovered",
    "Ending",
    "ForkSource",
    "Gate",
    "HookCall",
    "HookPart",
    "OperationUnavailable",
    "Origin",
    "PaneStart",
    "PermissionGate",
    "ProcessHandle",
    "ProcessSignature",
    "ReadResult",
    "SpawnedProcess",
    "UnsupportedOperation",
    "UpdateSink",
    "config_flags",
    "conversation_on_disk",
    "flag_value",
    "in_folder",
    "names_below",
    "read_only",
    # a steer's answer and the mapping of a `_session/steering` reply (level 139)
    "SteerResult",
    "steer_result_of",
    # an agent's schedules with the state the views show (level 111)
    "agent_schedule_view",
    # the model catalog (API level 70), `list_output` (71), what a driven session reports (72)
    "CatalogModel",
    "ModelCatalog",
    "list_output",
    "ModelsSeen",
    "SessionModels",
    "session_catalog",
    # the reported model of a session (73)
    "ReportedModel",
    "reported_update",
    "lines_backwards",
    # the reported model of a pane or foreign session, from its records (74)
    "newest_reported",
    # the same over records given newest first (level 134)
    "newest_reported_in",
    # the update vocabulary and transcript readers
    "EFFECTS",
    "PROVENANCE",
    "TURN_END_REASONS",
    "WRITES",
    "REMOTE_STUB",
    "Effect",
    "READ",
    "RUN",
    "FETCH",
    "SEARCH",
    "OTHER",
    "whole",
    "part",
    "text_update",
    "said_update",
    "turn_end_update",
    "effect_of",
    "raw_output_of",
    "compaction_update",
    "title_update",
    "head_records",
    "in_flight",
    "last_wrote",
    "newest_records",
    "read_records",
    "FileSource",
    # the transcript format of pi and omp
    "omp_identity",
    "omp_updates",
    "pi_family_records",
    "pi_family_reported_model",
    "session_header_version",
    # subagent and background-job readers
    "STEP_LENGTH",
    "Folded",
    "by_stat",
    "call_arguments",
    "described",
    "first_time",
    "head_and_tail",
    "job_row",
    "levels",
    "one_line",
    "stamp",
    "subagent_jobs",
    "titled",
    # skill-use readers
    "Uses",
    "pi_family_skill_uses",
    "in_time_order",
    "is_skill_file",
    "named",
    "with_subagents",
    # plan readers
    "checklist",
    "plan_progress",
    # handoff records
    "NOT_SAID",
    "Entry",
    "Item",
    "active_branch",
    "assistant_items",
    "blocks",
    "call_text",
    "text_of",
    # ACP
    "ACP_PROTOCOL_VERSION",
    "TextContentBlock",
    "AcpClient",
    "CLIENT_CAPABILITIES",
    "CLIENT_INFO",
    "Intercept",
    "acp_error_text",
    "spawn",
    # the omp/pi agent extension
    "ExtensionHook",
    "ExtensionHookPart",
    "installed_socket",
    "standing_env",
    "created_env",
    # hage's question tool in a created omp or pi session (#425)
    "HAGE_QUESTION_TOOL",
    "QUESTION_EVENT",
    "TURN_END_EVENT",
    "question_call",
    # an agent hook's own files: the shim and the agent's JSON settings
    "backup",
    "copy_shim",
    "STARTED_ENV",
    "HookFileKind",
    "InstallWrite",
    "read_json",
    "shim_current",
    "write_json",
    "default_home",
    "is_default_home",
    # the hage skill in the agent's own skill root (#532)
    "AgentSkill",
    # a process by PID and start time, and how to end a tree of them (level 133, concern 43)
    "PROCESS_LIST_TIMEOUT",
    "Proc",
    "ProcessKey",
    "descendants_of",
    "end_processes",
    "process_table",
    "read_process_record",
    "still_running",
    "write_process_record",
    # process and request helpers
    "is_alive",
    "new_request_id",
    "processes",
    "Paths",
    # the flag of hage's own model calls: such a process is no session's
    "NO_SESSION_PERSISTENCE",
    # doctor
    "Check",
    "Feature",
    "Fix",
    "Presence",
    "AutoFix",
    "hook_fix",
    "npm_fix",
    "npm_global",
    "Found",
    "binary",
    "channel",
    "diagnose_feature",
    "extension_loaded",
    "folder",
    "dead_hooks",
    "hook",
    "hook_off",
    "needs",
    "not_found",
    "PROBE_TIMEOUT",
    "STANDING_LOSS",
    "TERMINAL_STANDING_LOSS",
    "agent_skill",
    "terminal_standing",
    "QUESTION_LOSS",
    # an agent file's format marker against the tested value (level 141)
    "FORMAT_LOSS",
    "FORMAT_FIX",
    "format_marker",
    "newest_file",
    "first_json_record",
    "version_in",
    "LIVE_DELIVERY_LOSS",
    # schedule time (level 101): the cron and zone helpers an extension shares with core
    "MINUTE",
    "DAY",
    "WEEK",
    "UNIT_SECONDS",
    "cron_fire_times",
    "parse_cron",
    "local_zone",
    "span",
    "wall_time",
    "zone_name",
]
