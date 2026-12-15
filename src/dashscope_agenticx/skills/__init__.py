# -*- coding: utf-8 -*-
from __future__ import annotations

from dashscope_agenticx.skills.base import (
    BUILTIN_SKILLS,
    KNOWN_MCP_SERVICES,
    Skill,
    list_known_services,
    list_skills,
    load_skill_files,
    register,
    register_skill_file,
    render_skill,
    skills_summary_for_llm,
)
from dashscope_agenticx.skills.manager import (
    SkillManager,
    bind_skill_manager,
    get_skill_manager,
)

# All skills are now loaded from .agenticx/skills/*.md files via
# load_skill_files().
# No Python modules to import here.

__all__ = [
    "BUILTIN_SKILLS",
    "KNOWN_MCP_SERVICES",
    "Skill",
    "SkillManager",
    "bind_skill_manager",
    "get_skill_manager",
    "list_known_services",
    "list_skills",
    "load_skill_files",
    "register",
    "register_skill_file",
    "render_skill",
    "skills_summary_for_llm",
]
