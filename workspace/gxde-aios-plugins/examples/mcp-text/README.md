# 可选的只读 MCP 示例

`examples/mcp-text/` 提供一个只返回固定说明的 `describe` 工具，不随默认配置加载。要在自己的 DSH 配置中使用，请先复制示例到固定目录，在该副本执行 `node configure.mjs > cordis.patch.json`：生成的 stdio 配置指向这份脚本和当前 Node，仍为禁用。将本地副本作为 bundle 显式安装，选中该包后再启用 `gxde-mcp-text` 条目。工具名是 `mcp__gxde_text__describe`，例如传 `{"topic":"limits"}`。停用条目会撤下工具，无需卸载包。

启用作用于整个私有 profile，不是每次调用的独立授权。运行 `node cli.mjs --http 0` 可在回环地址使用 Streamable HTTP；每个示例进程只接受一个已初始化的 MCP 会话。后续请求须带服务端签发的会话标识，新客户端请启动新进程。这个标识只关联请求，不认证用户；该接口也不是旧版 GET/SSE 传输。

旧版 HTTP+SSE 需显式选择。在同一台机器启动 `node cli.mjs --sse 0`，将它打印的完整回环 URL 传给示例副本的 `node configure.mjs --sse URL > cordis.patch.json`。这个配置不启动服务，也不自动安装或启用插件。使用 DSH 的本地 bundle 安装流程安装该副本，选中包后启用 `gxde-mcp-text-legacy` 条目；该条目需要 `@deepseek-ai/dsh-mcp-client@0.2.2-rc.1` 和 `@modelcontextprotocol/client@2.2.0`。工具 `mcp__gxde_text_legacy__describe` 只接受 `identity` 或 `limits` 主题，例如 `{"topic":"identity"}`。每次调用单独请求 DSH 一次性批准；拒绝不发送 `tools/call`。这个入口要求旧式 GET 事件流给出同源 POST 地址，连接失败不会尝试其他传输。停用条目会撤下工具并断开事件流。
