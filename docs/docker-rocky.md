# Rocky Linux 上使用 Docker 部署 QDNA-ID

适用于 x86_64 服务器、Docker Engine 和带 `--wait`、`--wait-timeout` 的 Docker Compose v2 或更新版本。
运行 `uname -m`、`docker info`、`docker compose version` 检查环境。
使用有 Docker 权限的账号。下文默认在同一账号下操作，使用标准的 Docker Engine。
镜像包含 Python 3.11、本源 SDK 和前端。查询设备和运行实验需要能访问本源云。

## 首次启动

将离线包上传到服务器，在一个新的目录中解压。也可直接在项目源码目录执行部署脚本。

```bash
tar -xzf qdna-rocky-amd64.tar.gz
cd qdna-rocky
```

**如需沿用原有签名身份或历史实验，请先完成迁移。**
在此目录下创建 `qdna_data/`，通过 SSH/SFTP 将原项目的下列内容放入其中。
Windows 的虚拟环境无需复制。不要把密钥放到公共镜像或版本库。

```text
qdna_data/
  qdna_keys/
    hmac.key
    qdna_rsa_priv.pem
    qdna_rsa_pub.pem
  qdna_sessions/
  qdna_jobs/
  seeds_store.json
```

将数据目录的属主设置为运行脚本的普通账号。若用 root 运行脚本，
容器默认使用 10001:10001，此时仅对上述专用目录执行 `chown -R 10001:10001 qdna_data`。
可用 `chmod -R go-rwx qdna_data` 限制其他账号的读取权限。
全新部署可以跳过迁移，首次启动会生成新的 HMAC 与 RSA 密钥。
如果已有签名存档或密钥目录非空但密钥不齐，启动会中止，避免覆盖旧密钥。

```bash
bash deploy/rocky.sh
```

首次执行从当前环境读取 `QC_API`，未设置时提示隐藏输入，并保存到权限为 600 的 `.env`。
已有 `.env` 时沿用该文件，环境变量优先于同名文件配置。脚本在有 `qdna-image.tar` 时直接导入并启动，
否则从 Dockerfile 构建。镜像仅启动仪表盘，不自动启动定时计划或提交实验。
已有配置若手动修改了 `QDNA_DATA_DIR`，请先创建目录并确保 `QDNA_UID` 和 `QDNA_GID` 可写。
挂载使用 SELinux 私有标签 `Z`，只应指向本应用专用数据目录。

## 访问与维护

默认只监听服务器本地端口。在自己的电脑执行以下命令并保持连接，浏览器打开
[本地仪表盘](http://127.0.0.1:8501)。无需在防火墙开放 8501 端口。

```bash
ssh -N -L 8501:127.0.0.1:8501 用户名@服务器地址
```

在服务器的部署目录中执行以下命令查看状态和日志。最后一行只查询设备，不提交任务。

```bash
docker compose ps
docker compose logs --tail 100 dashboard
docker compose exec dashboard python /app/challenge.py --list
```

登录密钥变更后更新 `.env`，再用 `docker compose up -d --no-build --force-recreate` 重建容器。
修改端口可在 `.env` 增加 `QDNA_PORT=8502`，同时把 SSH 转发目标端口改为 8502。
停止服务用 `docker compose down`，再次启动用 `docker compose up -d --no-build`。
更新源码后使用 `docker compose up -d --build`，避免重复导入旧的离线镜像。
离线回归可在有构建网络的源码目录执行 `docker build --target test .`。

容器使用 `unless-stopped`，Docker 服务开机启动时可重启仪表盘。关闭网页或 SSH 隧道不影响采集。
当前定时计划只保存在进程内，容器重启后需在“定时任务”页重新启动。
更新或停止前请先在页面停止采集。已提交的任务可在更新后继续查询或补传。
新版离线包可解压到原部署目录的上级目录，保留原有 `.env` 与 `qdna_data/`，再运行 `bash deploy/rocky.sh`。
在“结果补传”页选择原任务并上传完整 JSON。任务默认不限时等待，平台已结束的残缺任务不会继续轮询。
实验、检查点和补传文件保存在宿主机 `qdna_data/`，
请单独备份该目录和 `.env`。无需另行启动 `config.py`。
