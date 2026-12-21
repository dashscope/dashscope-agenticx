# -*- coding: utf-8 -*-
"""Tool platform: M3-A registries + M3-B MCP/sandbox/lifecycle/data guard.

M3-A: T01/T02/T03 plugin/tool registration, HTTP/OpenAPI import, connection
binding. M3-B: T04 MCP catalog/session + remote version policy, T05 controlled
-code SandboxBackend kernel, T07 plugin lifecycle, SEC02/03/04 extension to all
backends and installable HTTP/MCP/code examples. All in-memory doubles; real
DB/HTTP/MCP-stdio/OS-isolation/network integration deferred to infra.
"""

from .data_guard import BackendDataGuard
from .examples import code_example, http_example, mcp_example
from .lifecycle import (
    CapabilityChangeRequiresReview,
    LifecycleRejected,
    PluginLifecycle,
)
from .mcp import (
    McpCatalog,
    McpProtocolMismatch,
    McpSessionDenied,
    McpSessionManager,
    RemoteVersionPolicy,
    RemoteVersionUnproven,
)
from .registry import (
    ConnectionRegistry,
    ConnectionRejected,
    ImportRejected,
    OpenApiImporter,
    PluginRegistry,
    TamperDetected,
    UnknownVersion,
)
from .sandbox import (
    BackendExecutionProfile,
    IsolationUnverified,
    SandboxBackend,
    SandboxCapabilityDenied,
    StepIdentityMismatch,
    StepManifest,
)

__all__ = [
    "BackendDataGuard",
    "BackendExecutionProfile",
    "CapabilityChangeRequiresReview",
    "ConnectionRegistry",
    "ConnectionRejected",
    "ImportRejected",
    "IsolationUnverified",
    "LifecycleRejected",
    "McpCatalog",
    "McpProtocolMismatch",
    "McpSessionDenied",
    "McpSessionManager",
    "OpenApiImporter",
    "PluginLifecycle",
    "PluginRegistry",
    "RemoteVersionPolicy",
    "RemoteVersionUnproven",
    "SandboxBackend",
    "SandboxCapabilityDenied",
    "StepIdentityMismatch",
    "StepManifest",
    "TamperDetected",
    "UnknownVersion",
    "code_example",
    "http_example",
    "mcp_example",
]
