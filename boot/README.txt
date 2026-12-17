铸想 ForgeForm 一键安装（Windows）

怎么用
  1. 解压本压缩包到任意目录
  2. 双击「铸想安装.bat」
  3. 等它跑完（会显示进度），然后按提示启动

它会做什么
  - 检查系统 / 显卡 / 磁盘 / 网络
  - 没有 Python 3.10+ 就自动装一个便携版（不碰系统 Python，不需要管理员）
  - 精简主包（约 3MB，core 功能；动作追踪素材按需下载）
  - 自动探测最快下载源（本站/Gitee/gh-proxy/GitHub），单连接拉 zip，SHA/CRC 校验；tar 流式仅兜底
  - 动作追踪（手势/面部）素材约 20MB：首次在「动作工坊」点追踪时按需下载，不占一键下载时间
  - 装 pip 依赖，跑自检
  - 默认装在非 C 盘（优先 D:\ForgeForm；D 不够 30GB 再看其它非 C 盘；只有 C 盘有空间时才装 C:\Users\<你>\ForgeForm）
  - 想装在桌面时，只会在桌面创建一个 ForgeForm 文件夹，程序/模型/作品全部在里面，不会把一堆文件夹散落在桌面
  - 也可以选其它文件夹；选盘根（如 D:\）会自动落到 D:\ForgeForm

关于模型
  安装器只装运行环境。出图/建模权重、Ollama 与对话模型现在一条命令装齐：
    cd D:\ForgeForm（按你实际安装位置）
    python tools\auto_setup.py
  （按本机显卡/内存自动选方案；6 GB 笔记本走直连 SD1.5 + 2mini，不装 ComfyUI。
    实测约 10-30 GB 下载，Ctrl+C 安全，重跑续传。）

要求
  - Windows 10/11 x64
  - 磁盘 ≥ 30 GB（含权重）
  - NVIDIA 显卡 8 GB 显存起；24 GB 可跑更大的模型
