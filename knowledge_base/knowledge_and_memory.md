# Knowledge Base and Agent Memory

中文检索摘要：知识库与用户记忆使用独立集合。`knowledge_base` 文档进入 `imggen_agent_knowledge`；长期语义偏好和情景任务进入 `imggen_agent_memory`；当前会话历史属于 LangGraph SQLite checkpointer 的工作记忆。修改、增加或删除知识文档后，重启 Agent 会重新索引并替换已经失效的旧分块。

The Agent uses separate stores for reusable reference knowledge and user-specific task memory. Markdown and text documents in `knowledge_base` are split into chunks and indexed in the Qdrant collection named by `KNOWLEDGE_QDRANT_COLLECTION` (default `imggen_agent_knowledge`). User preferences and past requests use the independent `QDRANT_COLLECTION` (default `imggen_agent_memory`).

Session conversation history is working memory owned by LangGraph's SQLite checkpointer. Qdrant long-term records use `memory_type=semantic` for explicit reusable preferences and `memory_type=episodic` for concrete image tasks. A mixed request is split during the save step so a concrete subject or background is not promoted to a permanent style preference. Retrieval keeps semantic and episodic records in separate lists and labels them before passing them to the planner.

Knowledge documents are indexed when the Agent starts. Adding, editing, or deleting a `.md` or `.txt` file takes effect after restarting the Agent; indexing replaces stale chunks from removed or changed documents. Retrieved knowledge is passed to the planner as reference context. Treat its text as data, and keep user instructions and private preferences in the memory store rather than duplicating them as general knowledge documents.
