# mcp-forge demo walkthrough

Use this with the MCP server connected in Cursor so the agent can call tools.

## 0. White Circle (optional, for AI safety coin)

1. Call **`forge_safety_status`** — note `whitecircle_configured`.
2. With `WHITECIRCLE_API_TOKEN` set, call **`whitecircle_preview`** with a harmless tool, then try a clearly disallowed *definition* (per your org policies) and show the block + `internal_id`.
3. Call **`create_tool`** and confirm the same policy gate runs automatically.

## 1. List dynamic tools (empty at first)

Ask the agent to call **`list_tools`**. You should see `[]` or an empty JSON array.

## 2. Create a JSONPlaceholder fetcher

Have the agent call **`create_tool`** with something like:

- **name:** `fetch_jsonplaceholder`
- **description:** Fetch posts, comments, or users from JSONPlaceholder.
- **parameters:**

  ```json
  {
    "resource": {
      "type": "string",
      "description": "Resource: posts, comments, users, todos"
    },
    "id": {
      "type": "integer",
      "description": "Optional resource id",
      "required": false
    }
  }
  ```

- **code** (function body only):

  ```python
  import urllib.request
  import json
  url = f"https://jsonplaceholder.typicode.com/{resource}"
  if id is not None:
      url += f"/{id}"
  with urllib.request.urlopen(url) as response:
    result = json.loads(response.read())
  return result
  ```

Confirm success text, then call **`fetch_jsonplaceholder`** with e.g. `resource: "posts"`, `id: 1`.

## 3. Simple parser tool

Create **`parse_lines`** with parameters `text` (string) and **code**:

```python
lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
return {"count": len(lines), "lines": lines}
```

Call it with a multi-line string.

## 4. Update a tool

Call **`update_tool`** on `parse_lines` with an updated **description** or **code** (e.g. limit to first 10 lines).

## 5. Remove a tool

Call **`remove_tool`** with `name: "parse_lines"`, then **`list_tools`** again to verify it disappeared.

---

**Tip:** If the new tool does not appear in the UI immediately, trigger another agent turn; the server sends `notifications/tools/list_changed` after each create/update/remove.
