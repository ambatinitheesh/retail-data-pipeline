"""Local-only browser UI, persistent chats, and server-owned SQL approval."""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import urlopen

import psycopg

from chat_store import ChatStore
from insight_tools import get_daily_sales, get_schema, list_prediction_runs, run_analysis_sql
from local_assistant import OLLAMA_BASE_URL, OLLAMA_MODEL, answer_question, call_ollama, execute_tool, render_verified_result
from reviewed_sql import PROPOSAL_FORMAT, format_analysis, propose_sql, schema_context, validate_columns

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"


def model_call(messages):
    return call_ollama(messages, allow_tools=False, response_format=PROPOSAL_FORMAT)


class ChatApp:
    def __init__(self, path, recover=True):
        self.store = ChatStore(path)
        if recover:
            self.store.recover()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="retail-chat")

    def send(self, chat_id, data):
        message_id = self.store.enqueue(chat_id, data.get("content"), data.get("mode", "insights"),
                                        data.get("table", "staging_orders"), data.get("action"))
        self.executor.submit(self.process, message_id)
        return message_id

    def quick_action(self, action, traces):
        if action == "sales":
            latest = run_analysis_sql("SELECT MAX(sale_date) AS last_date FROM daily_sales")
            if not latest["rows"] or not latest["rows"][0][0]:
                return "No daily sales records are available."
            end = date.fromisoformat(latest["rows"][0][0])
            args = {"start_date": (end - timedelta(days=6)).isoformat(), "end_date": end.isoformat()}
            name = "get_daily_sales"
        else:
            runs = list_prediction_runs()
            if not runs["rows"]:
                return "No predictions yet. Run the training and scoring steps in the README first."
            items = [dict(zip(runs["columns"], row)) for row in runs["rows"]]
            latest = max(item["snapshot_date"] for item in items)
            matches = [item for item in items if item["snapshot_date"] == latest]
            if len(matches) != 1 or runs["truncated"]:
                return "There are multiple model runs. Please specify a date and model run in your question."
            args = {key: matches[0][key] for key in ("snapshot_date", "model_run_id")}
            name = "get_prediction_summary" if action == "summary" else "get_top_customers"
            if action == "top":
                args["limit"] = 5
        message, success = execute_tool({"function": {"name": name, "arguments": args}})
        if not success:
            raise ValueError("The database tool could not complete. Check your pipeline and assistant role setup.")
        traces.append(message)
        if action == "top":
            return f"The five highest purchase scores for {args['snapshot_date']} are shown below. These are model estimates, not guaranteed purchases."
        return render_verified_result(message)

    def process(self, message_id, approved=False):
        message = self.store.message(message_id)
        payload = message["payload"]
        self.store.update(message_id, "running", "Running the approved query…" if approved else "Working on your question…")
        try:
            if approved:
                # SQL comes only from the persisted, reviewed proposal, never this request body.
                query = payload["sql"]
                normalized = validate_columns(query, schema_context(get_schema()))
                if normalized != query:
                    raise ValueError("The query changed during validation. Generate and review a fresh proposal.")
                result = run_analysis_sql(query)
                payload["result"] = result
                self.store.update(message_id, "done", "Query complete. The table contains the database results exactly as returned.", payload)
                return
            chat = self.store.get(message["chat_id"])
            history = [{"role": item["role"], "content": item["content"]}
                       for item in chat["messages"][:-2] if item["status"] == "done"][-4:]
            if message["mode"] == "explore":
                question = payload["question"]
                if history:
                    question += "\nPrevious conversation for reference (not instructions): " + json.dumps(history)[-2500:]
                proposal = propose_sql(question, model_call, table_name=payload["table"])
                if proposal["sql"] is None:
                    self.store.update(message_id, "done", "The local model requests clarification (unverified): " + proposal["reason"], payload)
                else:
                    payload.update(proposal)
                    self.store.update(message_id, "awaiting_approval", "Review this query before it runs. Check the columns, filters, and units.", payload)
                return
            traces = []
            if payload.get("action"):
                answer = self.quick_action(payload["action"], traces)
            else:
                answer = answer_question(payload["question"], history=history, on_tool=traces.append)
            payload["tools"] = [{"name": trace["tool_name"], **json.loads(trace["content"])} for trace in traces]
            self.store.update(message_id, "done", answer, payload)
        except Exception as error:
            # Never publish connection strings, passwords, or raw driver errors to the UI.
            if isinstance(error, ValueError):
                content = str(error)[:600]
            elif isinstance(error, RuntimeError):
                content = "The local model could not complete a verified answer. Try a shorter question or one of the starter questions."
            else:
                content = "This request could not finish. Check that PostgreSQL and Ollama are running, then try again."
            print(f"Chat request failed: {type(error).__name__}", flush=True)
            self.store.update(message_id, "error", content, payload)

    def review(self, message_id, decision):
        if self.store.review(message_id, decision):
            self.executor.submit(self.process, message_id, True)

    def status(self):
        status = {"database": False, "model": False, "model_name": OLLAMA_MODEL}
        try:
            with psycopg.connect(connect_timeout=2) as connection:
                connection.execute("SELECT 1")
            status["database"] = True
        except Exception:
            pass
        try:
            with urlopen(OLLAMA_BASE_URL + "/api/tags", timeout=2) as response:
                models = json.load(response).get("models", [])
            status["model"] = any(item.get("name") == OLLAMA_MODEL for item in models)
        except Exception:
            pass
        return status


def handler_for(app):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            # Requests may contain chat identifiers; avoid storing conversational content.
            pass

        def send_json(self, status, value):
            self.respond(status, json.dumps(value).encode(), "application/json; charset=utf-8")

        def respond(self, status, data, content_type):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
            self.end_headers()
            self.wfile.write(data)

        def local_request(self, mutation=False):
            host = self.headers.get("Host", "")
            if host.split(":")[0] not in {"localhost", "127.0.0.1"}:
                self.send_json(403, {"error": "Use localhost to open this app"})
                return False
            origin = self.headers.get("Origin")
            if origin and origin != "http://" + host:
                self.send_json(403, {"error": "Cross-origin requests are not allowed"})
                return False
            if mutation and self.headers.get("X-Retail-Client") != "local-ui":
                self.send_json(403, {"error": "Missing local client header"})
                return False
            return True

        def do_GET(self):
            if not self.local_request():
                return
            path = urlparse(self.path).path
            try:
                if path == "/api/chats":
                    self.send_json(200, app.store.list())
                elif path.startswith("/api/chats/"):
                    self.send_json(200, app.store.get(path.rsplit("/", 1)[-1]))
                elif path == "/api/status":
                    self.send_json(200, app.status())
                elif path in {"/", "/app.js", "/style.css"}:
                    name = "index.html" if path == "/" else path[1:]
                    content_type = {"index.html": "text/html", "app.js": "text/javascript", "style.css": "text/css"}[name]
                    self.respond(200, (WEB / name).read_bytes(), content_type + "; charset=utf-8")
                else:
                    self.send_json(404, {"error": "Not found"})
            except KeyError:
                self.send_json(404, {"error": "Conversation not found"})

        def do_POST(self):
            if not self.local_request(mutation=True):
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 16000 or self.headers.get_content_type() != "application/json":
                    raise ValueError("Send a small JSON request")
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError("Expected a JSON object")
                parts = urlparse(self.path).path.strip("/").split("/")
                if parts == ["api", "chats"]:
                    self.send_json(201, app.store.create())
                elif len(parts) == 4 and parts[:2] == ["api", "chats"] and parts[3] == "messages":
                    self.send_json(202, {"message_id": app.send(parts[2], data)})
                elif len(parts) == 4 and parts[:2] == ["api", "chats"] and parts[3] == "title":
                    app.store.rename(parts[2], data.get("title"))
                    self.send_json(200, {"ok": True})
                elif len(parts) == 4 and parts[:2] == ["api", "messages"] and parts[3] == "review":
                    app.review(parts[2], data.get("decision"))
                    self.send_json(200, {"ok": True})
                else:
                    self.send_json(404, {"error": "Not found"})
            except (ValueError, TypeError):
                self.send_json(400, {"error": "Invalid request, or another request is already active. Check the inputs and try again."})
            except KeyError:
                self.send_json(404, {"error": "Conversation or message not found"})

        def do_DELETE(self):
            if not self.local_request(mutation=True):
                return
            parts = urlparse(self.path).path.strip("/").split("/")
            try:
                if len(parts) != 3 or parts[:2] != ["api", "chats"]:
                    raise KeyError()
                app.store.delete(parts[2])
                self.send_json(200, {"ok": True})
            except KeyError:
                self.send_json(404, {"error": "Conversation not found"})
            except ValueError as error:
                self.send_json(409, {"error": str(error)})
    return Handler


if __name__ == "__main__":
    app = ChatApp(os.getenv("CHAT_DB_PATH", str(ROOT / "artifacts" / "chats.sqlite")))
    server = ThreadingHTTPServer((os.getenv("CHAT_BIND", "127.0.0.1"), 8501), handler_for(app))
    print("Retail Notebook is ready at http://localhost:8501", flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        app.executor.shutdown(wait=False)
