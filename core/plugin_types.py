from __future__ import annotations

import inspect
import logging
import pkgutil
from dataclasses import dataclass
from importlib import import_module
from importlib.metadata import entry_points
from types import ModuleType
from typing import Any, TypeVar

from pydantic import BaseModel

logger = logging.getLogger(__name__)

TPlugin = TypeVar("TPlugin", bound=object)

HYDROGEN_API_VERSION = "1"


class EmptyPluginConfig(BaseModel):
    pass


@dataclass(frozen=True)
class PluginLoadError:
    plugin_kind: str
    source: str
    message: str


@dataclass(frozen=True)
class PluginDescriptor:
    plugin: object
    source: str


@dataclass(frozen=True)
class PluginGroupConfig:
    package_names: list[str]
    entry_point_group: str
    plugin_kind: str


def discover_plugins(
    group_config: PluginGroupConfig,
    base_class: type[TPlugin],
) -> tuple[list[PluginDescriptor], list[PluginLoadError]]:
    descriptors: list[PluginDescriptor] = []
    errors: list[PluginLoadError] = []

    for package_name in group_config.package_names:
        try:
            for plugin_class in _discover_plugin_classes(package_name, base_class):
                descriptors.append(
                    PluginDescriptor(plugin=plugin_class(), source=f"package:{package_name}")
                )
        except Exception as exc:
            logger.exception(
                "failed to discover %s package %s", group_config.plugin_kind, package_name
            )
            errors.append(
                PluginLoadError(
                    plugin_kind=group_config.plugin_kind,
                    source=f"package:{package_name}",
                    message=str(exc),
                )
            )

    try:
        available_entry_points = entry_points(group=group_config.entry_point_group)
    except TypeError:
        available_entry_points = entry_points().select(group=group_config.entry_point_group)

    for entry_point in available_entry_points:
        try:
            candidate = entry_point.load()
            plugin = _instantiate_entry_point_plugin(candidate, base_class)
            descriptors.append(
                PluginDescriptor(
                    plugin=plugin,
                    source=f"entry-point:{group_config.entry_point_group}:{entry_point.name}",
                )
            )
        except Exception as exc:
            logger.exception(
                "failed to load %s entry point %s",
                group_config.plugin_kind,
                entry_point.name,
            )
            errors.append(
                PluginLoadError(
                    plugin_kind=group_config.plugin_kind,
                    source=f"entry-point:{group_config.entry_point_group}:{entry_point.name}",
                    message=str(exc),
                )
            )

    return descriptors, errors


def ensure_plugin_config_model(plugin: object) -> type[BaseModel]:
    config_model = getattr(plugin, "config_model", EmptyPluginConfig)
    if not inspect.isclass(config_model) or not issubclass(config_model, BaseModel):
        raise TypeError(f"plugin {type(plugin).__name__} has invalid config_model")
    return config_model


def _instantiate_entry_point_plugin(candidate: Any, base_class: type[TPlugin]) -> TPlugin:
    if inspect.isclass(candidate):
        if not issubclass(candidate, base_class):
            raise TypeError(f"{candidate.__name__} is not a {base_class.__name__}")
        if inspect.isabstract(candidate):
            raise TypeError(f"{candidate.__name__} is abstract")
        return candidate()

    if not isinstance(candidate, base_class):
        raise TypeError(f"entry point did not return {base_class.__name__}")
    return candidate


def _discover_plugin_classes(
    package_name: str, base_class: type[TPlugin]
) -> tuple[type[TPlugin], ...]:
    package = import_module(package_name)
    modules = [package, *(_load_modules(package))]
    discovered: list[type[TPlugin]] = []
    seen: set[type[object]] = set()

    for module in modules:
        for _, candidate in inspect.getmembers(module, inspect.isclass):
            if candidate in seen:
                continue
            if candidate is base_class or not issubclass(candidate, base_class):
                continue
            if inspect.isabstract(candidate):
                continue
            if candidate.__module__ != module.__name__:
                continue

            seen.add(candidate)
            discovered.append(candidate)

    return tuple(discovered)


def _load_modules(package: ModuleType) -> list[ModuleType]:
    if not hasattr(package, "__path__"):
        return []

    modules: list[ModuleType] = []
    for module_info in pkgutil.walk_packages(package.__path__, prefix=f"{package.__name__}."):
        modules.append(import_module(module_info.name))

    return modules
