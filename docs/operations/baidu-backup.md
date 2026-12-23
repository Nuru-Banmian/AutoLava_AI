# 把自动备份保存到百度网盘

适用于 Linux x86_64 或 ARM64 服务器上的 Docker Compose 生产部署。默认关闭。启用后，系统将完整的 `.sqlite3` 文件原样上传到自己的百度网盘，**不额外加密**。文件中含全部经营记录、账号信息和密码哈希，请使用私密目录，不要分享。

## 首次启用

1. 先按 [README 的部署步骤](../../README.md#部署) 更新 API 和 Web 镜像。用 SSH 登录服务器，进入平时执行 `docker compose up` 的目录，该目录中有 `compose.yaml`。运行下面的命令，保留这个终端窗口。

   ```sh
   docker compose exec autolava-api python -m app.scripts.baidu_backup setup
   ```

2. 核对目标目录「我的应用数据 → bdpan → AutoLava → 数据库备份」。同意后输入 `y` 并回车。程序会从百度下载并校验 [bdpan](https://github.com/baidu-netdisk/bdpan-storage) 3.9.0。首次授权时，阅读终端中的安全提示，同意后再输入 `y` 并回车。
3. 用自己的手机或电脑浏览器打开终端显示的完整百度授权链接，确认登录的是要存备份的账号，在百度页面授权。不要转发链接，也不用在服务器里输入网盘密码或复制令牌。
4. 网页显示成功后，回到服务器终端按回车。程序会检查并创建缺少的网盘目录。看到「目录已就绪」就完成了。已有有效授权时会跳过浏览器步骤。无需重启，也不会立即上传已有备份。
5. 用主管理员打开「更多 → 系统状态 → 百度网盘自动备份」。首次配置后应显示「已启用，等待下次自动备份」。自动备份默认在罗马时间每天 03:00 运行，生产服务启动时当天缺少有效快照也会补做。下次任务结束后刷新页面，查看上传结果和 UTC 时间。去网盘目录核对当天的 `autolava-YYYYMMDD.sqlite3`。点击「下载数据库备份」只会下载到本机，无法测试自动上传。

## 更换目录、查看配置和停用

自定义目录写成 `bdpan` 下的相对路径。下例会保存到「我的应用数据 → bdpan → 门店管理 → 每日备份」。目录切换只影响后续自动备份，已有文件留在原处。

```sh
docker compose exec autolava-api python -m app.scripts.baidu_backup setup --directory '门店管理/每日备份'
```

在服务器查看当前目录和启用状态。此命令不联网，实际上传结果请看系统状态页。

```sh
docker compose exec autolava-api python -m app.scripts.baidu_backup status
```

停用后续上传，保留授权和已上传文件。需要解绑时，再到百度账号的授权管理中撤销授权。

```sh
docker compose exec autolava-api python -m app.scripts.baidu_backup disable
```

## 故障处理与恢复

- 若显示 `No module named app.scripts.baidu_backup`，检查服务器是否已经加载并启动含该功能的新 API 镜像。首次配置要求容器可访问百度下载和授权服务。
- 若授权链接过期或网盘授权失效，重新运行 `setup`，使用最新的链接。使用过自定义目录时请带上原来的 `--directory` 参数。请保护数据卷中的 `/data/.baidu-backup/`，里面保存了工具、目标目录及授权信息，不能对外提供。
- 本地快照失败时跳过上传。网盘上传失败时检查授权、网络、目录和网盘剩余空间。本地三日保留和原有 SSH 复制独立运行。系统不会自动补传失败的旧文件，下一次自动备份会上传新的快照。
- 网盘端不跟随本地三日清理。遇到同名不同内容时，工具会另存副本。请定期检查网盘空间。
- 上传成功表示百度工具确认了文件落点。恢复前先从网盘下载完整文件，按[隔离恢复说明](offsite-backup.md#隔离恢复演练)验证副本，再按 [README 的恢复步骤](../../README.md#数据备份与恢复)停服恢复。不要覆盖运行中的数据库。
