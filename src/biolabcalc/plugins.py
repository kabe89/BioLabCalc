"""
Module: biolabcalc.plugins
Component: Zero-Dependency Plugin Discovery & Extension Registry
Architectural Role: Discovers and registers external lab plugins, custom backbones,
enzymes, themes, and protocols via importlib.metadata entry_points and local
BIOLABCALC_HOME/plugins/ directories.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .profile import get_biolabcalc_home

logger = logging.getLogger(__name__)

REGISTERED_EXPERIMENTS: Dict[str, Dict[str, Any]] = {}
REGISTERED_ANALYZERS: Dict[str, Dict[str, Any]] = {}


def register_experiment(
    name: str,
    category: str = "Custom",
    description: str = "",
) -> Callable[[Any], Any]:
    """Decorator registering a custom experiment class or callable with BioLabCalc."""
    key = str(name).strip()
    if not key:
        raise ValueError("Experiment plugin name must be non-empty.")

    def _decorator(obj: Any) -> Any:
        REGISTERED_EXPERIMENTS[key] = {
            "name": key,
            "category": str(category),
            "description": str(description),
            "target": obj,
        }
        return obj

    return _decorator


def register_analyzer(
    name: str,
    assay_type: str = "general",
    description: str = "",
) -> Callable[[Any], Any]:
    """Decorator registering a custom bioassay/data analyzer callable or class."""
    key = str(name).strip()
    if not key:
        raise ValueError("Analyzer plugin name must be non-empty.")

    def _decorator(obj: Any) -> Any:
        REGISTERED_ANALYZERS[key] = {
            "name": key,
            "assay_type": str(assay_type),
            "description": str(description),
            "target": obj,
        }
        return obj

    return _decorator


def get_registered_experiments() -> Dict[str, Dict[str, Any]]:
    """Return a shallow copy of decorator-registered experiment extensions."""
    return dict(REGISTERED_EXPERIMENTS)


def get_registered_analyzers() -> Dict[str, Dict[str, Any]]:
    """Return a shallow copy of decorator-registered analyzer extensions."""
    return dict(REGISTERED_ANALYZERS)

STANDARD_PLUGIN_GROUPS: Tuple[str, ...] = (
    "biolabcalc.plugins",
    "biolabcalc.backbones",
    "biolabcalc.enzymes",
    "biolabcalc.themes",
    "biolabcalc.protocols",
    "biolabcalc.eln_parsers",
)


@dataclass(frozen=True)
class PluginRecord:
    """Descriptor for a discovered or loaded BioLabCalc plugin extension."""

    name: str
    group: str
    source: str  # "entry_point" or "local_file"
    path_or_module: str
    loaded: bool
    description: str = ""
    error: Optional[str] = None


def get_plugins_dir() -> Path:
    """Return the user's local plugins directory in BIOLABCALC_HOME/plugins/."""
    p = get_biolabcalc_home() / "plugins"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _get_entry_points(group: str) -> List[Any]:
    """Retrieve entry points safely across Python 3.8 through 3.15."""
    try:
        from importlib.metadata import entry_points
    except ImportError:
        return []

    try:
        eps = entry_points(group=group)
        return list(eps)
    except TypeError:
        # Fallback for Python 3.8 and 3.9 dict-returning interface
        try:
            all_eps = entry_points()
            if isinstance(all_eps, dict):
                return list(all_eps.get(group, []))
            return [ep for ep in all_eps if getattr(ep, "group", None) == group]
        except Exception:
            return []
    except Exception:
        return []


def discover_plugins(group: str = "biolabcalc.plugins") -> Tuple[PluginRecord, ...]:
    """
    Discover all installed plugins from python entry points and the local plugins directory.
    """
    records: List[PluginRecord] = []
    seen_names = set()

    # 1. Discover via entry points
    for ep in _get_entry_points(group):
        ep_name = getattr(ep, "name", str(ep))
        ep_val = getattr(ep, "value", "")
        seen_names.add(ep_name)
        records.append(
            PluginRecord(
                name=ep_name,
                group=group,
                source="entry_point",
                path_or_module=ep_val,
                loaded=False,
                description=f"Entry point {group}:{ep_name}",
            )
        )

    # 2. Discover via local directory BIOLABCALC_HOME/plugins/
    plugins_dir = get_plugins_dir()
    if plugins_dir.is_dir():
        try:
            items = sorted(plugins_dir.iterdir())
        except OSError as e:
            logger.warning("Failed to list plugins directory %s: %s", plugins_dir, e)
            items = []

        for item in items:
            if item.name.startswith((".", "_")):
                continue
            try:
                if item.is_file() and item.suffix == ".py":
                    plugin_name = item.stem
                    if plugin_name not in seen_names:
                        seen_names.add(plugin_name)
                        records.append(
                            PluginRecord(
                                name=plugin_name,
                                group=group,
                                source="local_file",
                                path_or_module=str(item.resolve()),
                                loaded=False,
                                description=f"Local Python plugin: {item.name}",
                            )
                        )
                elif item.is_dir() and (item / "plugin.json").is_file():
                    plugin_name = item.name
                    manifest_path = item / "plugin.json"
                    desc = "Local directory plugin"
                    err_msg: Optional[str] = None
                    try:
                        data = json.loads(manifest_path.read_text(encoding="utf-8"))
                        if isinstance(data, dict):
                            desc = str(data.get("description", desc))
                        else:
                            err_msg = "Malformed plugin.json: expected JSON object"
                    except Exception as exc:
                        err_msg = f"Malformed plugin.json: {exc}"
                    if plugin_name not in seen_names:
                        seen_names.add(plugin_name)
                        records.append(
                            PluginRecord(
                                name=plugin_name,
                                group=group,
                                source="local_file",
                                path_or_module=str(manifest_path.resolve()),
                                loaded=False,
                                description=desc,
                                error=err_msg,
                            )
                        )
            except Exception as exc:
                logger.warning("Skipping malformed plugin entry %s: %s", item, exc)

    return tuple(records)


def load_plugin_module(record: PluginRecord) -> Optional[Any]:
    """
    Load and execute a plugin module from an entry point or local .py file.
    Isolates malformed plugins so syntax/import/runtime errors never poison sys.modules or crash callers.
    """
    if record.source == "entry_point":
        try:
            for ep in _get_entry_points(record.group):
                if getattr(ep, "name", None) == record.name:
                    return ep.load()
        except Exception as e:
            logger.warning("Failed to load entry point plugin %s: %s", record.name, e)
            return None

    elif record.source == "local_file":
        if not record.path_or_module or "\n" in record.path_or_module or len(record.path_or_module) >= 255:
            return None
        try:
            target_path = Path(record.path_or_module)
            is_file = target_path.is_file()
        except OSError:
            return None
        if not is_file:
            return None

        py_file: Optional[Path] = None

        if target_path.suffix == ".py":
            py_file = target_path
        elif target_path.name == "plugin.json":
            plugin_dir = target_path.parent.resolve()
            entry_name = "main.py"
            try:
                manifest_data = json.loads(target_path.read_text(encoding="utf-8"))
                if not isinstance(manifest_data, dict):
                    return None
                entry_name = str(manifest_data.get("entry", "main.py"))
            except Exception as e:
                logger.warning("Failed to parse plugin.json for %s: %s", record.name, e)
                return None

            try:
                candidate = (plugin_dir / entry_name).resolve()
                if os.path.commonpath([str(plugin_dir), str(candidate)]) != str(plugin_dir):
                    logger.warning("Blocked path traversal in plugin %s entry: %s", record.name, entry_name)
                    return None
                if candidate.is_file():
                    py_file = candidate
                elif (plugin_dir / "__init__.py").is_file():
                    py_file = (plugin_dir / "__init__.py").resolve()
                elif (plugin_dir / "main.py").is_file():
                    py_file = (plugin_dir / "main.py").resolve()
            except (OSError, ValueError) as e:
                logger.warning("Invalid entry path in plugin %s: %s", record.name, e)
                return None

        if py_file and py_file.is_file():
            module_name = f"biolabcalc_plugin_{record.name}"
            try:
                spec = importlib.util.spec_from_file_location(module_name, str(py_file))
                if spec and spec.loader:
                    mod = importlib.util.module_from_spec(spec)
                    sys.modules[module_name] = mod
                    spec.loader.exec_module(mod)
                    return mod
            except Exception as e:
                sys.modules.pop(module_name, None)
                logger.warning("Failed to load local plugin %s: %s", record.name, e)
                return None

    return None


def load_all_plugins(group: str = "biolabcalc.plugins") -> Tuple[PluginRecord, ...]:
    """
    Discover and safely load all plugins in a group, isolating malformed plugins
    and recording per-plugin status/errors without raising.
    """
    loaded_records: List[PluginRecord] = []
    for rec in discover_plugins(group=group):
        if rec.error:
            loaded_records.append(rec)
            continue
        mod = load_plugin_module(rec)
        if mod is not None:
            loaded_records.append(
                PluginRecord(
                    name=rec.name,
                    group=rec.group,
                    source=rec.source,
                    path_or_module=rec.path_or_module,
                    loaded=True,
                    description=rec.description,
                    error=None,
                )
            )
        else:
            loaded_records.append(
                PluginRecord(
                    name=rec.name,
                    group=rec.group,
                    source=rec.source,
                    path_or_module=rec.path_or_module,
                    loaded=False,
                    description=rec.description,
                    error=f"Failed to load plugin '{rec.name}'",
                )
            )
    return tuple(loaded_records)
