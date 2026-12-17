"""Подготовка профиля в целевом окружении Anki."""

import sys
from importlib import import_module
from pathlib import Path

ProfileManager = import_module("aqt.profiles").ProfileManager

root, name, locale, theme, create = sys.argv[1:6]
manager = ProfileManager(Path(root))
manager.setupMeta()
if create == "1":
    manager.set_update_check(False)
    manager.set_check_for_addon_updates(False)
    manager.setLang("ru_RU")
    manager.create(name)
    manager.addonFolder()
if locale:
    manager.setLang(locale)
    manager.load(name)
    theme_module = import_module("aqt.theme")
    manager.set_theme(theme_module.Theme.DARK if theme == "dark" else theme_module.Theme.LIGHT)
    manager.save()
manager.db.close()
