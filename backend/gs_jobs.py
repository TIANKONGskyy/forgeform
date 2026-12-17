"""Single-job offline reconstruction queue for the local Studio server."""
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time

FILES = {"scene.ply", "scene.splat", "preview.jpg", "reference.jpg", "report.json"}


class GaussianJobs:
    def __init__(self, root):
        self.root = root
        self.out = root / "outputs" / "gaussian"
        self.lock = threading.RLock()
        self.job = {"state": "idle"}
        self.proc = None

    def history(self):
        with self.lock:
            items = []
            for folder in sorted(self.out.glob("*"), reverse=True):
                if (re.fullmatch(r"[0-9]{14}-[a-f0-9]{10}", folder.name)
                        and not folder.is_symlink() and (folder/"report.json").is_file()):
                    items.append(folder.name)
                if len(items) >= 24:
                    break
            return dict(job=self.job.copy(), history=items)

    def artifact(self, key, name):
        if name not in FILES or not re.fullmatch(r"[0-9]{14}-[a-f0-9]{10}", key):
            raise ValueError("无效的文件请求")
        path = self.out/key/name
        if (path.resolve()!=self.out.resolve()/key/name or not path.is_file()
                or not (path.parent/"report.json").is_file() or path.stat().st_size>160*1024**2):
            raise ValueError("文件不存在或还未生成")
        return path.read_bytes()

    def start(self, stream, count, start, duration, quality, mode="object"):
        mode = str(mode or "object").strip().lower()
        if not (0<count<=2*1024**3):
            raise ValueError("请使用不超过 2 GB 的视频")
        if mode not in ("object","scene"):
            raise ValueError("重建模式只能是 object / scene")
        if not (0<=start<=86400 and 1<=duration<=12 and quality in ("fast","fine","pro")) and mode=="object":
            raise ValueError("片段长度需在 1 到 12 秒之间")
        if mode=="scene" and not (0<=start<=86400 and 8<=duration<=60 and quality in ("fast","fine","pro")):
            raise ValueError("场景模式需要 8 到 60 秒的视频片段")
        with self.lock:
            if self.job["state"] in ("running","uploading","cancelling"):
                raise ValueError("本机已有重建任务")
            self.out.mkdir(parents=True,exist_ok=True)
            if shutil.disk_usage(self.out).free<count+250*1024**2:
                raise ValueError("输出盘剩余空间不足")
            key = time.strftime("%Y%m%d%H%M%S-")+secrets.token_hex(5)
            folder = self.out/key
            folder.mkdir()
            job = self.job = dict(id=key,state="uploading",progress=0,message="正在读入视频",mode=mode)
        source = folder/"input.video"
        try:
            with source.open("xb") as f:
                while count:
                    block = stream.read(min(count,1024**2))
                    if not block:
                        raise ValueError("读取视频中断")
                    f.write(block)
                    count -= len(block)
            with self.lock:
                if job["state"]=="cancelling":
                    source.unlink(missing_ok=True)
                    job.update(state="cancelled",message="任务已取消")
                else:
                    job.update(state="running",message="正在解码")
                    threading.Thread(target=self._run,args=(source,start,duration,quality,job),daemon=True).start()
                return job.copy()
        except Exception:
            source.unlink(missing_ok=True)
            with self.lock:
                job.update(state="failed",message="读取视频失败")
            raise

    def cancel(self, key):
        with self.lock:
            if not key or key != self.job.get("id"):
                raise ValueError("任务编号已变化")
            if self.job["state"] in ("running","uploading"):
                self.job.update(state="cancelling",message="正在停止")
                if self.proc and self.proc.poll() is None:
                    self.proc.terminate()
            return self.job.copy()

    def _run(self, source, start, duration, quality, job):
        reason = "重建失败，请检查视频格式和本地计算环境"
        success = False
        try:
            exe = self.root/".venv"/"Scripts"/"python.exe"
            module = "backend.gs_scene" if job.get("mode")=="scene" else "backend.gs_reconstruct"
            cmd = [str(exe) if exe.exists() else sys.executable, "-u", "-m", module,
                   str(source.resolve()), str(start), str(duration), quality]
            with (source.parent/"worker.log").open("w",encoding="utf-8") as log:
                with self.lock:
                    if job["state"]=="cancelling":
                        return
                    self.proc = subprocess.Popen(cmd,cwd=self.root,env=dict(os.environ,PYTHONUTF8="1"),
                        stdout=subprocess.PIPE,stderr=subprocess.STDOUT,encoding="utf-8",errors="replace",
                        creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
                with self.proc as proc:
                    for line in proc.stdout:
                        print(line,file=log,end="",flush=True)
                        if "out of memory" in line.lower():
                            reason = "显存不足，请使用快速档或释放显存后重试"
                        try:
                            item = json.loads(line)
                        except ValueError:
                            continue
                        if not isinstance(item,dict) or "progress" not in item:
                            continue
                        with self.lock:
                            if job["state"]=="running":
                                job.update(progress=item["progress"],message=item["message"])
                            if item["progress"]==0:
                                reason = item["message"]
                    success = proc.wait()==0 and all((source.parent/n).is_file() for n in FILES)
        except OSError as exc:
            reason = f"无法启动本地重建 · {exc}"
        finally:
            with self.lock:
                self.proc = None
                try:
                    source.unlink(missing_ok=True)
                except OSError:
                    reason = "视频临时副本清理失败，请检查输出文件夹"
                    success = False
                if job["state"]=="cancelling":
                    job.update(state="cancelled",message="任务已取消")
                elif success:
                    job.update(state="done")
                else:
                    job.update(state="failed",message=reason)
