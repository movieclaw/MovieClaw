"""供宿主按单文件加载的入口，内部包从自己的目录导入。"""

import sys
from pathlib import Path

_root = str(Path(__file__).resolve().parent)
sys.path.insert(0, _root)
try:
    # 宿主只清理入口自己的缓存。内部包也要重载，才能在热升级和回滚时切换版本。
    for _name in tuple(sys.modules):
        if _name == "pan_deliver" or _name.startswith("pan_deliver."):
            del sys.modules[_name]
    import pan_deliver

    plugin = pan_deliver.apply
finally:
    sys.path.remove(_root)
