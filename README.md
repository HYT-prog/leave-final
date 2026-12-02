# 课题组请假审批系统（Flask + SQLite）

20–30 人内部使用：邀请暗语注册、批量请假、审批扣减、额度追加、角色管理、操作日志。

**本版本是平铺结构：所有文件直接放仓库根目录即可。上传后创建 Codespace，会自动安装依赖、启动服务、打开网页。**

## 上传与运行

1. GitHub 新建 **Private** 仓库，不要勾 Add a README。
2. 点 **uploading an existing file**，把本文件夹里**所有文件**一次性拖进去（不要漏掉 `.devcontainer.json`，文件名开头有个点）。
3. Commit changes。
4. 仓库页 **Code** → **Codespaces** → **Create codespace on main**。
5. 等 2–3 分钟，浏览器自动打开登录页。

默认账号 `admin`，密码 `Admin@12345`。登录后立刻改密码，并在“系统设置”改邀请暗语。

## 发给同事

在 Codespaces 的 **Ports / 端口** 面板右键 `5000` → **Port Visibility** → **Public**，复制地址发出去（只需设置一次）。

## 注意

- Codespaces 闲置约 30 分钟会自动停止，免费额度约每月 120 小时；适合试用，不适合每天正式使用。
- 删除 Codespace 会连 `instance/leave.db` 一起删除，重要数据请下载备份。
- 端口设为 Public 后任何拿到网址的人都能打开登录页，所以必须改默认密码。
- 正式长期使用，建议放到学校服务器或一台常开的电脑。

## 规则

- 5 类假期：年假、病假、不开心假、福利假、其他
- 全天 1 天/自然日；上午/下午 0.5 天/自然日；周末节假日照常计入
- 剩余 = 总额度 − 已同意 − 待审核
- 一次最多提交 10 条
- 默认额度：年假 5、病假 10、不开心假 1、福利假 0、其他 2

## 本地运行

```bash
pip install -r requirements.txt
python app.py
```
