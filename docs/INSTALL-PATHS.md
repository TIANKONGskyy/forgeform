# 一键安装：默认盘与桌面落点（v5.15.1）

`forgeform-setup.bat` / `boot/install.ps1` / `boot/ff_boot.py` 统一遵守下面的路径规则；
规则集中在 `boot/install_paths.ps1`，Python 侧在 `boot/ff_boot.py`（`choose_default_dest` / `normalize_dest`）。

## 默认安装位置

优先级（从高到低）：

1. **D 盘** 空闲 ≥ 30GB → `D:\ForgeForm`
2. 其它**非 C 盘**空闲 ≥ 30GB（取空闲最大的）→ `<盘>:\ForgeForm`
3. 非 C 盘空闲 ≥ 10GB（取空闲最大的）→ `<盘>:\ForgeForm`
4. 只有 C 盘有可用空间 → `C:\Users\<用户>\ForgeForm`（不是桌面、不是 `C:\ForgeForm`）

- 只把本地固定盘/移动盘算作候选；CD-ROM、网络盘忽略。
- 默认不会选桌面；交互式安装的文件夹选择器从**已存在的父目录**打开（D:\ 不存在 `D:\ForgeForm` 时不会悄悄跳回桌面），并提示默认位置。
- 磁盘剩余 < 10GB 时安装器会直接报错退出。

## 选桌面 / 盘根 / 用户目录

| 你选的路径 | 实际安装到 |
|---|---|
| `C:\Users\<你>\Desktop` | `C:\Users\<你>\Desktop\ForgeForm`（整个应用一个文件夹） |
| `C:\Users\<你>\Desktop\ForgeForm` | 保持不变 |
| `C:\Users\<你>\Desktop\某个子目录` | 保持不变（视为你已自行建好的目录） |
| `D:\`（盘根） | `D:\ForgeForm` |
| `C:\Users\<你>`（用户目录） | `C:\Users\<你>\ForgeForm` |
| 其它已选文件夹 | 保持不变 |

安装后数据布局（都在这个根目录内）：

```text
D:\ForgeForm\            # 或 Desktop\ForgeForm\
  app.py / backend / ui / tools / boot / docs / tests
  models/  projects/  outputs/  runtime/  logs/  plugins/  skills/
  .installer/            # 便携 Python 与安装缓存（也跟随安装根目录，不另占 C 盘）
  config.json
  启动.bat / launch-gui.ps1 / update.ps1
```

桌面只会多出**一个快捷方式** `铸想 ForgeForm.lnk`；不会把 `backend/models/outputs/projects/runtime` 等目录散落在桌面。

## 验证

```powershell
# 当前机器默认（D 150GB+）→ D:\ForgeForm
powershell -NoProfile -ExecutionPolicy Bypass -Command ". .\boot\install_paths.ps1; Get-DefaultDest"

# 桌面 → 桌面\ForgeForm（只解析，不安装）
powershell -NoProfile -ExecutionPolicy Bypass -Command ". .\boot\install_paths.ps1; Resolve-InstallDest ([Environment]::GetFolderPath('Desktop'))"
```

- 单测：`tests/test_installer_paths.py`（默认盘优先级、仅 C 回退、桌面/盘根/用户目录归一化、ff_boot 桌面安装只生成 `ForgeForm` 一个文件夹、setup 载荷包含 `install_paths.ps1`）。
- 实装验证见 `outputs/audit/2026-12-17/RELEASE-5.15.1.md`。

## 注意

- 直接 `ff_boot.py install`（不传 `--dest`）也走同一套默认规则；`--dest` 为桌面或盘根时同样归一化。
- 从旧版升级到 D:\ForgeForm：保留 `config/models/projects/outputs/logs`，不会移动已有数据。
- 若桌面上已有旧版散落目录（`Desktop\backend` 等），安装器不会自动合并/删除用户文件；请先手动把它们收进 `Desktop\ForgeForm` 或删除。
