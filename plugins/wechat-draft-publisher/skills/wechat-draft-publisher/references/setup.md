# 公众号草稿助手首次配置

## 原则

- 只把文章写入公众号草稿箱。
- 最后的预览、审核和发布始终由用户在公众号后台完成。
- `AppSecret` 只保存在本机 `~/.config/wechat-draft-publisher/config.json`，文件权限为 `600`。不要把密钥发到聊天中，也不要放进工作区或 Git 仓库。

## 一次性配置

1. 登录 [微信公众平台](https://mp.weixin.qq.com/)。
2. 在公众号后台找到开发接口相关设置，获取该公众号的 `AppID` 和 `AppSecret`。
3. 在本机终端运行：

   ```bash
   wechat-draft configure
   ```

4. 按提示输入 `AppID`、`AppSecret` 和默认作者名。输入 `AppSecret` 时终端不会回显。
5. 查询当前调用出口 IP：

   ```bash
   wechat-draft public-ip
   ```

6. 把显示的 IPv4 地址加入公众号后台的接口 IP 白名单。
7. 验证连通性：

   ```bash
   wechat-draft doctor
   ```

## 常见错误

| 错误码 | 含义 | 处理方式 |
| --- | --- | --- |
| `40164` | 调用 IP 不在白名单 | 以微信报错中显示的 IPv4 地址为准，把它加入公众号后台白名单，然后重新运行 `doctor` |
| `40125` | `AppSecret` 不正确 | 重新运行 `configure` |
| `40013` | `AppID` 不正确 | 重新运行 `configure` |
| `40243` | `AppSecret` 已冻结 | 在公众号后台解冻后再运行 `doctor` |
| `89503` | 本次 IP 调用需要管理员确认 | 由公众号管理员在微信侧确认 |
| `89506` / `89507` | 管理员拒绝了本次 IP 调用 | 等待限制时间结束，再与管理员确认后重试 |

家庭网络或移动热点的公网 IP 可能变化。本机代理也可能按域名使用不同出口，因此 `public-ip` 的普通查询结果与微信接口实际看到的地址可能不同。出现 `40164` 时，以微信报错中显示的 IPv4 地址为准并更新白名单。如果经常变化，再考虑把脚本放到拥有固定出口 IP 的服务器上运行。

## 文章源文件

文章 Markdown 可以保存在任意工作区。图片路径建议使用相对于 Markdown 文件的本地相对路径。

可以复制 Skill 内的模板开始写：

```text
skills/wechat-draft-publisher/assets/article-template.md
```

成功创建或更新草稿后，脚本会在以下目录保存 HTML 和 JSON 回执：

```text
~/.local/share/wechat-draft-publisher/receipts/
```

可以在运行 `configure` 时使用 `--archive-dir` 覆盖回执目录，也可以设置环境变量 `WECHAT_DRAFT_ARCHIVE_DIR`。

## 官方接口

- [稳定版 Access Token](https://developers.weixin.qq.com/doc/service/api/base/api_getstableaccesstoken)
- [新增草稿](https://developers.weixin.qq.com/doc/service/api/draftbox/draftmanage/api_draft_add)
- [更新草稿](https://developers.weixin.qq.com/doc/service/api/draftbox/draftmanage/api_draft_update)
- [获取草稿列表](https://developers.weixin.qq.com/doc/service/api/draftbox/draftmanage/api_draft_batchget)
- [上传正文图片](https://developers.weixin.qq.com/doc/service/api/material/permanent/api_uploadimage)
- [上传永久素材](https://developers.weixin.qq.com/doc/service/api/material/permanent/api_addmaterial)
