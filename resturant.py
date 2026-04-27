import argparse
import json
import os
from typing import Any, Dict, List, Optional


DATA_FILENAME = os.path.join(os.path.dirname(__file__), "restaurant_data.json")


def load_data(path: Optional[str] = None) -> Dict[str, Any]:
    path = path or DATA_FILENAME
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_data(data: Dict[str, Any], path: Optional[str] = None) -> None:
    path = path or DATA_FILENAME
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def list_categories(data: Dict[str, Any]) -> List[str]:
    return [c.get("category") for c in data.get("menu", [])]


def list_items(data: Dict[str, Any], category: Optional[str] = None) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for c in data.get("menu", []):
        if category and c.get("category") != category:
            continue
        items.extend(c.get("items", []))
    return items


def find_items(data: Dict[str, Any], query: str) -> List[Dict[str, Any]]:
    q = query.lower()
    results: List[Dict[str, Any]] = []
    for item in list_items(data):
        if q in item.get("name", "").lower() or q in item.get("description", "").lower():
            results.append(item)
    return results


def add_item(data: Dict[str, Any], category: str, item: Dict[str, Any]) -> None:
    for c in data.setdefault("menu", []):
        if c.get("category") == category:
            c.setdefault("items", []).append(item)
            return
    data.setdefault("menu", []).append({"category": category, "items": [item]})


def ask_agent(question: str, data: Dict[str, Any], openai_api_key: Optional[str] = None) -> str:
    try:
        from openai import OpenAI
    except Exception:
        return "OpenAI SDK not available. Install `openai` package to use this feature."

    api_key = openai_api_key or os.environ.get("OPENAI_API_KEY")
    if not api_key:
        return "No OpenAI API key configured (set OPENAI_API_KEY)."

    client = OpenAI(api_key=api_key)

    # Define local tool implementations
    def tool_get_categories() -> List[str]:
        return list_categories(data)

    def tool_list_items(category: Optional[str] = None) -> List[Dict[str, Any]]:
        return list_items(data, category)

    def tool_search_items(query: str) -> List[Dict[str, Any]]:
        return find_items(data, query)

    def tool_get_full() -> Dict[str, Any]:
        return data

    # Function definitions for the model (JSON Schema)
    functions = [
        {
            "name": "get_categories",
            "description": "Return a list of menu categories.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
        {
            "name": "list_items",
            "description": "Return items, optionally filtered by category.",
            "parameters": {
                "type": "object",
                "properties": {"category": {"type": "string"}},
                "required": [],
            },
        },
        {
            "name": "search_items",
            "description": "Search items by name or description.",
            "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
        },
        {
            "name": "get_full_data",
            "description": "Return the full restaurant data as JSON.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    ]

    system_msg = "You are a restaurant assistant. Use the available tools to retrieve menu data; do not invent facts."
    user_msg = question

    # First request: let model decide whether to call a tool
    resp1 = client.chat.completions.create(
        model="gpt-4.1-mini",
        messages=[{"role": "system", "content": system_msg}, {"role": "user", "content": user_msg}],
        functions=functions,
        function_call="auto",
    )

    msg1 = resp1.choices[0].message
    # If the model called a function, execute it and provide the result back
    func = getattr(msg1, "function_call", None) or (msg1.get("function_call") if isinstance(msg1, dict) else None)
    if func:
        # extract function name and args
        name = func.get("name") if isinstance(func, dict) else getattr(func, "name", None)
        args_str = func.get("arguments") if isinstance(func, dict) else getattr(func, "arguments", None)
        try:
            args = json.loads(args_str) if args_str else {}
        except Exception:
            args = {}

        # Map to local tool
        result = None
        if name == "get_categories":
            result = tool_get_categories()
        elif name == "list_items":
            result = tool_list_items(category=args.get("category"))
        elif name == "search_items":
            result = tool_search_items(query=args.get("query", ""))
        elif name == "get_full_data":
            result = tool_get_full()
        else:
            result = {"error": "unknown function"}

        function_response = json.dumps(result, ensure_ascii=False)

        # Send the function result back to the model to produce a final answer
        resp2 = client.chat.completions.create(
            model="gpt-4.1-mini",
            messages=[
                {"role": "system", "content": system_msg},
                {"role": "user", "content": user_msg},
                {"role": "function", "name": name, "content": function_response},
            ],
        )
        final_msg = resp2.choices[0].message
        return getattr(final_msg, "content", final_msg.get("content", str(resp2)))

    # No function call: return assistant reply
    return getattr(msg1, "content", msg1.get("content", str(resp1)))


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Restaurant tools CLI")
    sub = parser.add_subparsers(dest="cmd")

    sub.add_parser("categories", help="List menu categories")

    p_list = sub.add_parser("list", help="List items (optionally by category)")
    p_list.add_argument("--category", "-c", help="Category name", default=None)

    p_search = sub.add_parser("search", help="Search items by name/description")
    p_search.add_argument("query", help="Search query")

    p_add = sub.add_parser("add", help="Add an item to a category")
    p_add.add_argument("category", help="Category name")
    p_add.add_argument("name", help="Item name")
    p_add.add_argument("price", type=float, help="Price")
    p_add.add_argument("--description", "-d", default="", help="Description")

    p_ask = sub.add_parser("ask", help="Ask the AI assistant about the restaurant data")
    p_ask.add_argument("question", help="Question to ask")
    p_ask.add_argument("--openai-key", help="OpenAI API key (optional)")

    args = parser.parse_args(argv)
    if not args.cmd:
        parser.print_help()
        return 1

    data = load_data()

    if args.cmd == "categories":
        for c in list_categories(data):
            print(c)
        return 0

    if args.cmd == "list":
        for item in list_items(data, args.category):
            print(f"{item.get('name')} — {item.get('price')} ({item.get('description','')})")
        return 0

    if args.cmd == "search":
        for item in find_items(data, args.query):
            print(f"{item.get('name')} — {item.get('price')} ({item.get('description','')})")
        return 0

    if args.cmd == "add":
        item = {"name": args.name, "price": args.price, "description": args.description}
        add_item(data, args.category, item)
        save_data(data)
        print("Item added.")
        return 0

    if args.cmd == "ask":
        resp = ask_agent(args.question, data, openai_api_key=args.openai_key)
        print(resp)
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
