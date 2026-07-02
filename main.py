from __future__ import annotations

import argparse
import re
import threading
from dataclasses import dataclass
from io import StringIO
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText
from typing import Iterable
from urllib.parse import urlparse

import pandas as pd
import requests
from bs4 import BeautifulSoup, Tag


APP_NAME = "Web Scraper Tool"
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/126.0.0.0 Safari/537.36"
)
DEFAULT_TIMEOUT = 15
MAX_PREVIEW_ROWS = 100


@dataclass
class TableResult:
    index: int
    label: str
    dataframe: pd.DataFrame

    @property
    def row_count(self) -> int:
        return int(self.dataframe.shape[0])

    @property
    def column_count(self) -> int:
        return int(self.dataframe.shape[1])


@dataclass
class FetchResult:
    requested_url: str
    final_url: str
    status_code: int
    title: str
    html: str
    visible_text: str
    tables: list[TableResult]


class ScraperError(Exception):
    """Raised when fetching or parsing a page fails in a user-facing way."""


class WebScraperService:
    def fetch_page(self, url: str, user_agent: str, timeout: float) -> FetchResult:
        normalized_url = self._normalize_url(url)
        headers = {"User-Agent": user_agent.strip() or DEFAULT_USER_AGENT}

        try:
            response = requests.get(normalized_url, headers=headers, timeout=timeout)
            response.raise_for_status()
        except requests.exceptions.Timeout as exc:
            raise ScraperError(
                f"タイムアウトしました。{timeout:.1f}秒以内に応答がありませんでした。"
            ) from exc
        except requests.exceptions.HTTPError as exc:
            status_code = exc.response.status_code if exc.response is not None else "unknown"
            raise ScraperError(f"HTTPエラーが発生しました。status={status_code}") from exc
        except requests.exceptions.RequestException as exc:
            raise ScraperError(f"ページ取得に失敗しました: {exc}") from exc

        response.encoding = response.encoding or response.apparent_encoding or "utf-8"
        html = response.text
        soup = BeautifulSoup(html, "html.parser")

        title = self._extract_title(soup)
        visible_text = self._extract_visible_text(soup)
        tables = self._extract_tables(soup)

        return FetchResult(
            requested_url=normalized_url,
            final_url=response.url,
            status_code=response.status_code,
            title=title,
            html=html,
            visible_text=visible_text,
            tables=tables,
        )

    def _normalize_url(self, url: str) -> str:
        trimmed = url.strip()
        if not trimmed:
            raise ScraperError("URLを入力してください。")

        parsed = urlparse(trimmed)
        if not parsed.scheme:
            trimmed = f"https://{trimmed}"
            parsed = urlparse(trimmed)

        if parsed.scheme not in {"http", "https"}:
            raise ScraperError("URLは http:// または https:// で始まる必要があります。")
        if not parsed.netloc:
            raise ScraperError("URL形式が不正です。ドメインを確認してください。")
        return trimmed

    def _extract_title(self, soup: BeautifulSoup) -> str:
        if soup.title and soup.title.get_text(strip=True):
            return soup.title.get_text(strip=True)

        headline = soup.find(["h1", "h2"])
        if isinstance(headline, Tag):
            text = headline.get_text(" ", strip=True)
            if text:
                return text
        return "(タイトルなし)"

    def _extract_visible_text(self, soup: BeautifulSoup) -> str:
        cleaned = BeautifulSoup(str(soup), "html.parser")
        for tag in cleaned(["script", "style", "noscript"]):
            tag.extract()

        text = cleaned.get_text("\n", strip=True)
        return self._compact_blank_lines(text)

    def _extract_tables(self, soup: BeautifulSoup) -> list[TableResult]:
        tables: list[TableResult] = []
        for index, table_tag in enumerate(soup.find_all("table"), start=1):
            dataframe = self._table_to_dataframe(table_tag)
            label = self._build_table_label(index, table_tag, dataframe)
            tables.append(TableResult(index=index, label=label, dataframe=dataframe))
        return tables

    def _build_table_label(self, index: int, table_tag: Tag, dataframe: pd.DataFrame) -> str:
        candidates = [
            self._get_text(table_tag.find("caption")),
            table_tag.get("aria-label"),
            table_tag.get("summary"),
            table_tag.get("title"),
            table_tag.get("id"),
        ]
        class_names = table_tag.get("class", [])
        if class_names:
            candidates.append(" ".join(class_names))

        heading = table_tag.find_previous(["h1", "h2", "h3", "h4", "h5", "h6"])
        if isinstance(heading, Tag):
            candidates.append(self._get_text(heading))

        label = next((value for value in candidates if value and value.strip()), f"Table {index}")
        label = self._limit_text(self._compact_whitespace(label), 60)
        return f"{index}. {label} ({dataframe.shape[0]}x{dataframe.shape[1]})"

    def _table_to_dataframe(self, table_tag: Tag) -> pd.DataFrame:
        try:
            parsed_tables = pd.read_html(StringIO(str(table_tag)))
            if parsed_tables:
                dataframe = parsed_tables[0]
                return self._normalize_dataframe(dataframe)
        except Exception:
            pass
        return self._fallback_table_to_dataframe(table_tag)

    def _fallback_table_to_dataframe(self, table_tag: Tag) -> pd.DataFrame:
        header_row: list[str] | None = None
        data_rows: list[list[str]] = []

        for tr in table_tag.find_all("tr"):
            cells = tr.find_all(["th", "td"])
            if not cells:
                continue

            expanded_values: list[str] = []
            for cell in cells:
                cell_text = self._compact_whitespace(cell.get_text(" ", strip=True))
                colspan = self._safe_int(cell.get("colspan"), default=1)
                expanded_values.extend([cell_text] * max(colspan, 1))

            if header_row is None and all(cell.name == "th" for cell in cells):
                header_row = expanded_values
                continue

            data_rows.append(expanded_values)

        if header_row is None:
            column_count = max((len(row) for row in data_rows), default=1)
            header_row = [f"Column {index}" for index in range(1, column_count + 1)]

        expected_columns = max(len(header_row), max((len(row) for row in data_rows), default=0))
        header_row = self._pad_row(header_row, expected_columns, fill_with="")
        normalized_rows = [self._pad_row(row, expected_columns, fill_with="") for row in data_rows]

        dataframe = pd.DataFrame(normalized_rows, columns=self._deduplicate_headers(header_row))
        return self._normalize_dataframe(dataframe)

    def _normalize_dataframe(self, dataframe: pd.DataFrame) -> pd.DataFrame:
        normalized = dataframe.copy()
        normalized = normalized.reset_index(drop=True)
        normalized.columns = self._normalize_columns(normalized.columns)
        normalized = normalized.fillna("")
        normalized = normalized.astype(str)
        return normalized

    def _normalize_columns(self, columns: Iterable[object]) -> list[str]:
        normalized: list[str] = []
        seen: dict[str, int] = {}

        for index, column in enumerate(columns, start=1):
            if isinstance(column, tuple):
                raw_name = " | ".join(str(part).strip() for part in column if str(part).strip())
            else:
                raw_name = str(column).strip()

            raw_name = raw_name if raw_name and raw_name.lower() != "nan" else f"Column {index}"
            count = seen.get(raw_name, 0)
            seen[raw_name] = count + 1
            normalized.append(raw_name if count == 0 else f"{raw_name}_{count + 1}")

        return normalized

    def _deduplicate_headers(self, headers: list[str]) -> list[str]:
        return self._normalize_columns(headers)

    def _compact_blank_lines(self, text: str) -> str:
        return re.sub(r"\n{3,}", "\n\n", text).strip()

    def _compact_whitespace(self, text: str) -> str:
        return re.sub(r"\s+", " ", text).strip()

    def _limit_text(self, text: str, max_length: int) -> str:
        if len(text) <= max_length:
            return text
        return f"{text[: max_length - 3]}..."

    def _pad_row(self, row: list[str], size: int, fill_with: str) -> list[str]:
        return row + [fill_with] * max(0, size - len(row))

    def _safe_int(self, value: object, default: int) -> int:
        try:
            return int(str(value))
        except (TypeError, ValueError):
            return default

    def _get_text(self, tag: Tag | None) -> str | None:
        if tag is None:
            return None
        return tag.get_text(" ", strip=True)


class WebScraperApp(tk.Tk):
    def __init__(self, initial_url: str = "", auto_fetch: bool = False) -> None:
        super().__init__()

        self.service = WebScraperService()
        self.current_result: FetchResult | None = None
        self.preview_rows: list[str] = []

        self.title(APP_NAME)
        self.geometry("1360x860")
        self.minsize(1080, 720)
        self.configure(bg="#edf3f8")
        self.option_add("*Font", ("Yu Gothic UI", 10))

        self.url_var = tk.StringVar(value=initial_url)
        self.user_agent_var = tk.StringVar(value=DEFAULT_USER_AGENT)
        self.timeout_var = tk.StringVar(value=str(DEFAULT_TIMEOUT))
        self.page_title_var = tk.StringVar(value="タイトル: -")
        self.page_url_var = tk.StringVar(value="取得URL: -")
        self.page_status_var = tk.StringVar(value="HTTP Status: -")
        self.table_summary_var = tk.StringVar(value="表を選択するとここに詳細が表示されます。")
        self.status_var = tk.StringVar(value="URLを入力して「HTML取得」を押してください。")

        self.style = ttk.Style(self)
        self._configure_styles()
        self._build_ui()
        self._reset_result_views()
        self._set_status("準備完了。URLを入力してください。", tone="info")

        if auto_fetch and initial_url.strip():
            self.after(400, self.start_fetch)

    def _configure_styles(self) -> None:
        self.style.theme_use("clam")
        self.style.configure("TFrame", background="#edf3f8")
        self.style.configure("TLabelframe", background="#edf3f8", borderwidth=1)
        self.style.configure("TLabelframe.Label", background="#edf3f8", foreground="#203447")
        self.style.configure("TLabel", background="#edf3f8", foreground="#203447")
        self.style.configure("Header.TLabel", font=("Yu Gothic UI Semibold", 11), foreground="#17324d")
        self.style.configure("Info.TLabel", foreground="#4f677c")
        self.style.configure("Primary.TButton", font=("Yu Gothic UI Semibold", 10))
        self.style.configure("Treeview", rowheight=26, font=("Consolas", 10))
        self.style.configure("Treeview.Heading", font=("Yu Gothic UI Semibold", 10))
        self.style.map(
            "Treeview",
            background=[("selected", "#d8ecff")],
            foreground=[("selected", "#102538")],
        )

    def _build_ui(self) -> None:
        root_frame = ttk.Frame(self, padding=16)
        root_frame.pack(fill="both", expand=True)

        header_frame = ttk.Frame(root_frame)
        header_frame.pack(fill="x")

        ttk.Label(header_frame, text=APP_NAME, style="Header.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        ttk.Label(
            header_frame,
            text="Webページの表・タイトル・HTMLテキストを取得し、CSV / Excel / JSON / TXTに保存します。",
            style="Info.TLabel",
        ).grid(row=1, column=0, sticky="w", pady=(4, 0))

        request_frame = ttk.LabelFrame(root_frame, text="取得設定", padding=12)
        request_frame.pack(fill="x", pady=(14, 10))

        request_frame.columnconfigure(1, weight=1)
        request_frame.columnconfigure(3, weight=1)

        ttk.Label(request_frame, text="URL").grid(row=0, column=0, sticky="w", padx=(0, 8), pady=4)
        self.url_entry = ttk.Entry(request_frame, textvariable=self.url_var)
        self.url_entry.grid(row=0, column=1, columnspan=3, sticky="ew", pady=4)

        ttk.Label(
            request_frame,
            text="例: https://www.w3schools.com/html/html_tables.asp",
            style="Info.TLabel",
        ).grid(row=1, column=1, columnspan=3, sticky="w")

        ttk.Label(request_frame, text="User-Agent").grid(
            row=2, column=0, sticky="w", padx=(0, 8), pady=(10, 4)
        )
        self.user_agent_entry = ttk.Entry(request_frame, textvariable=self.user_agent_var)
        self.user_agent_entry.grid(row=2, column=1, sticky="ew", pady=(10, 4))

        ttk.Label(request_frame, text="Timeout(秒)").grid(
            row=2, column=2, sticky="w", padx=(12, 8), pady=(10, 4)
        )
        self.timeout_entry = ttk.Entry(request_frame, textvariable=self.timeout_var, width=12)
        self.timeout_entry.grid(row=2, column=3, sticky="w", pady=(10, 4))

        action_frame = ttk.Frame(request_frame)
        action_frame.grid(row=3, column=0, columnspan=4, sticky="ew", pady=(12, 0))

        self.fetch_button = ttk.Button(
            action_frame, text="HTML取得", style="Primary.TButton", command=self.start_fetch
        )
        self.fetch_button.pack(side="left")

        self.clear_button = ttk.Button(action_frame, text="画面クリア", command=self.clear_all)
        self.clear_button.pack(side="left", padx=(8, 0))

        self.progress = ttk.Progressbar(action_frame, mode="indeterminate", length=220)
        self.progress.pack(side="left", padx=(16, 0))

        info_frame = ttk.Frame(root_frame)
        info_frame.pack(fill="x", pady=(0, 10))

        ttk.Label(info_frame, textvariable=self.page_title_var).pack(anchor="w")
        ttk.Label(info_frame, textvariable=self.page_url_var).pack(anchor="w", pady=(4, 0))
        ttk.Label(info_frame, textvariable=self.page_status_var).pack(anchor="w", pady=(4, 0))

        self.status_label = tk.Label(
            root_frame,
            textvariable=self.status_var,
            anchor="w",
            padx=12,
            pady=8,
            bg="#d9ebfb",
            fg="#123456",
        )
        self.status_label.pack(fill="x", pady=(0, 12))

        content_pane = ttk.Panedwindow(root_frame, orient="horizontal")
        content_pane.pack(fill="both", expand=True)

        left_panel = ttk.Frame(content_pane, padding=(0, 0, 12, 0))
        right_panel = ttk.Frame(content_pane)
        content_pane.add(left_panel, weight=3)
        content_pane.add(right_panel, weight=7)

        self._build_table_list(left_panel)
        self._build_right_panel(right_panel)
        self._build_export_bar(root_frame)

    def _build_table_list(self, parent: ttk.Frame) -> None:
        frame = ttk.LabelFrame(parent, text="検出した表一覧", padding=10)
        frame.pack(fill="both", expand=True)
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)

        columns = ("label", "rows", "columns")
        self.tables_tree = ttk.Treeview(frame, columns=columns, show="headings", height=18)
        self.tables_tree.heading("label", text="表名")
        self.tables_tree.heading("rows", text="Rows")
        self.tables_tree.heading("columns", text="Cols")
        self.tables_tree.column("label", width=360, anchor="w")
        self.tables_tree.column("rows", width=80, anchor="center")
        self.tables_tree.column("columns", width=80, anchor="center")
        self.tables_tree.grid(row=0, column=0, sticky="nsew")
        self.tables_tree.bind("<<TreeviewSelect>>", self.on_table_selected)

        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=self.tables_tree.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.tables_tree.configure(yscrollcommand=scrollbar.set)

    def _build_right_panel(self, parent: ttk.Frame) -> None:
        notebook = ttk.Notebook(parent)
        notebook.pack(fill="both", expand=True)

        preview_tab = ttk.Frame(notebook, padding=10)
        text_tab = ttk.Frame(notebook, padding=10)
        html_tab = ttk.Frame(notebook, padding=10)
        notebook.add(preview_tab, text="表プレビュー")
        notebook.add(text_tab, text="抽出テキスト")
        notebook.add(html_tab, text="HTML")

        ttk.Label(preview_tab, textvariable=self.table_summary_var, wraplength=760).pack(
            anchor="w", pady=(0, 8)
        )
        self._build_preview_tree(preview_tab)

        ttk.Label(
            text_tab,
            text="script / style を除いた可視テキストです。業務確認や要約の下書きに使えます。",
            style="Info.TLabel",
        ).pack(anchor="w", pady=(0, 8))
        self.visible_text_area = ScrolledText(
            text_tab,
            wrap="word",
            font=("Consolas", 10),
            relief="solid",
            borderwidth=1,
        )
        self.visible_text_area.pack(fill="both", expand=True)
        self.visible_text_area.configure(state="disabled")

        ttk.Label(
            html_tab,
            text="レスポンス本文のHTMLです。TXT保存ボタンではこの内容を保存します。",
            style="Info.TLabel",
        ).pack(anchor="w", pady=(0, 8))
        self.html_text_area = ScrolledText(
            html_tab,
            wrap="none",
            font=("Consolas", 10),
            relief="solid",
            borderwidth=1,
        )
        self.html_text_area.pack(fill="both", expand=True)
        self.html_text_area.configure(state="disabled")

    def _build_preview_tree(self, parent: ttk.Frame) -> None:
        frame = ttk.Frame(parent)
        frame.pack(fill="both", expand=True)
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)

        self.preview_tree = ttk.Treeview(frame, show="headings")
        self.preview_tree.grid(row=0, column=0, sticky="nsew")

        y_scrollbar = ttk.Scrollbar(frame, orient="vertical", command=self.preview_tree.yview)
        x_scrollbar = ttk.Scrollbar(frame, orient="horizontal", command=self.preview_tree.xview)
        y_scrollbar.grid(row=0, column=1, sticky="ns")
        x_scrollbar.grid(row=1, column=0, sticky="ew")

        self.preview_tree.configure(
            yscrollcommand=y_scrollbar.set,
            xscrollcommand=x_scrollbar.set,
        )

    def _build_export_bar(self, parent: ttk.Frame) -> None:
        frame = ttk.LabelFrame(parent, text="保存", padding=12)
        frame.pack(fill="x", pady=(12, 0))

        self.csv_button = ttk.Button(frame, text="CSV保存", command=self.save_csv)
        self.excel_button = ttk.Button(frame, text="Excel保存", command=self.save_excel)
        self.json_button = ttk.Button(frame, text="JSON保存", command=self.save_json)
        self.html_button = ttk.Button(frame, text="HTMLをTXT保存", command=self.save_html_txt)

        self.csv_button.pack(side="left")
        self.excel_button.pack(side="left", padx=(8, 0))
        self.json_button.pack(side="left", padx=(8, 0))
        self.html_button.pack(side="left", padx=(8, 0))

        self._update_export_buttons(table_exports_enabled=False, html_export_enabled=False)

    def start_fetch(self) -> None:
        try:
            timeout = self._parse_timeout()
            url = self.service._normalize_url(self.url_var.get())
        except ScraperError as exc:
            self._handle_error(str(exc))
            return

        user_agent = self.user_agent_var.get().strip() or DEFAULT_USER_AGENT
        self._reset_result_views()
        self._set_loading_state(True)
        self._set_status("HTMLを取得しています。しばらく待ってください。", tone="info")

        worker = threading.Thread(
            target=self._fetch_worker,
            args=(url, user_agent, timeout),
            daemon=True,
        )
        worker.start()

    def _fetch_worker(self, url: str, user_agent: str, timeout: float) -> None:
        try:
            result = self.service.fetch_page(url=url, user_agent=user_agent, timeout=timeout)
        except ScraperError as exc:
            self.after(0, lambda: self._handle_error(str(exc)))
            return
        except Exception as exc:
            self.after(0, lambda: self._handle_error(f"予期しないエラー: {exc}"))
            return

        self.after(0, lambda: self._apply_fetch_result(result))

    def _apply_fetch_result(self, result: FetchResult) -> None:
        self.current_result = result
        self._set_loading_state(False)

        self.page_title_var.set(f"タイトル: {result.title}")
        self.page_url_var.set(f"取得URL: {result.final_url}")
        self.page_status_var.set(f"HTTP Status: {result.status_code}")
        self._populate_tables(result.tables)
        self._set_text(self.visible_text_area, result.visible_text)
        self._set_text(self.html_text_area, result.html)

        if result.tables:
            first_table_id = str(result.tables[0].index)
            self.tables_tree.selection_set(first_table_id)
            self.tables_tree.focus(first_table_id)
            self.tables_tree.see(first_table_id)
            self.show_table_preview(result.tables[0])
            status_message = f"取得成功。{len(result.tables)}件のtableタグを検出しました。"
        else:
            self._show_preview_message("表プレビュー対象のtableタグはありません。")
            status_message = "取得成功。tableタグは見つかりませんでした。HTMLとテキストは保存できます。"

        self._update_export_buttons(
            table_exports_enabled=bool(result.tables),
            html_export_enabled=True,
        )
        self._set_status(status_message, tone="success")

    def _populate_tables(self, tables: list[TableResult]) -> None:
        for item_id in self.tables_tree.get_children():
            self.tables_tree.delete(item_id)

        for table in tables:
            self.tables_tree.insert(
                "",
                "end",
                iid=str(table.index),
                values=(table.label, table.row_count, table.column_count),
            )

    def on_table_selected(self, _event: object | None = None) -> None:
        table = self._get_selected_table()
        if table is not None:
            self.show_table_preview(table)

    def show_table_preview(self, table: TableResult) -> None:
        preview_df = table.dataframe.head(MAX_PREVIEW_ROWS)
        self._render_preview_dataframe(preview_df)
        self.table_summary_var.set(
            f"{table.label} | 全{table.row_count}行 x {table.column_count}列 | "
            f"プレビューは先頭{min(table.row_count, MAX_PREVIEW_ROWS)}行まで表示"
        )

    def _render_preview_dataframe(self, dataframe: pd.DataFrame) -> None:
        columns = list(dataframe.columns)

        for item_id in self.preview_tree.get_children():
            self.preview_tree.delete(item_id)

        if not columns:
            self.preview_tree.configure(columns=("message",))
            self.preview_tree.heading("message", text="message")
            self.preview_tree.column("message", width=500, anchor="w")
            self.preview_tree.insert("", "end", values=("表示できる表データがありません。",))
            return

        self.preview_tree.configure(columns=columns)
        for column in columns:
            self.preview_tree.heading(column, text=column)
            self.preview_tree.column(column, width=160, anchor="w", stretch=True)

        for _, row in dataframe.iterrows():
            values = [str(value) for value in row.tolist()]
            self.preview_tree.insert("", "end", values=values)

    def save_csv(self) -> None:
        table = self._get_selected_table()
        if table is None:
            self._handle_error("CSV保存するには表を1つ選択してください。")
            return

        filename = self._suggest_filename(table, ".csv")
        path = filedialog.asksaveasfilename(
            title="CSV保存",
            defaultextension=".csv",
            initialfile=filename,
            filetypes=[("CSV files", "*.csv")],
        )
        if not path:
            return

        try:
            table.dataframe.to_csv(path, index=False, encoding="utf-8-sig")
        except Exception as exc:
            self._handle_error(f"CSV保存に失敗しました: {exc}")
            return

        self._set_status(f"CSV保存完了: {path}", tone="success")

    def save_excel(self) -> None:
        table = self._get_selected_table()
        if table is None:
            self._handle_error("Excel保存するには表を1つ選択してください。")
            return

        path = filedialog.asksaveasfilename(
            title="Excel保存",
            defaultextension=".xlsx",
            initialfile=self._suggest_filename(table, ".xlsx"),
            filetypes=[("Excel files", "*.xlsx")],
        )
        if not path:
            return

        try:
            table.dataframe.to_excel(path, index=False, engine="openpyxl")
        except Exception as exc:
            self._handle_error(f"Excel保存に失敗しました: {exc}")
            return

        self._set_status(f"Excel保存完了: {path}", tone="success")

    def save_json(self) -> None:
        table = self._get_selected_table()
        if table is None:
            self._handle_error("JSON保存するには表を1つ選択してください。")
            return

        path = filedialog.asksaveasfilename(
            title="JSON保存",
            defaultextension=".json",
            initialfile=self._suggest_filename(table, ".json"),
            filetypes=[("JSON files", "*.json")],
        )
        if not path:
            return

        try:
            table.dataframe.to_json(path, orient="records", force_ascii=False, indent=2)
        except Exception as exc:
            self._handle_error(f"JSON保存に失敗しました: {exc}")
            return

        self._set_status(f"JSON保存完了: {path}", tone="success")

    def save_html_txt(self) -> None:
        if self.current_result is None:
            self._handle_error("保存できるHTMLがありません。先にページ取得を実行してください。")
            return

        suggested_name = self._sanitize_filename(f"{self.current_result.title}_html", ".txt")
        path = filedialog.asksaveasfilename(
            title="HTMLをTXT保存",
            defaultextension=".txt",
            initialfile=suggested_name,
            filetypes=[("Text files", "*.txt")],
        )
        if not path:
            return

        try:
            Path(path).write_text(self.current_result.html, encoding="utf-8")
        except Exception as exc:
            self._handle_error(f"TXT保存に失敗しました: {exc}")
            return

        self._set_status(f"HTMLをTXT保存しました: {path}", tone="success")

    def clear_all(self) -> None:
        self.url_var.set("")
        self.user_agent_var.set(DEFAULT_USER_AGENT)
        self.timeout_var.set(str(DEFAULT_TIMEOUT))
        self._reset_result_views()
        self._set_status("画面をクリアしました。", tone="info")

    def _reset_result_views(self) -> None:
        self.current_result = None
        self.page_title_var.set("タイトル: -")
        self.page_url_var.set("取得URL: -")
        self.page_status_var.set("HTTP Status: -")
        self.table_summary_var.set("表を選択するとここに詳細が表示されます。")
        self._set_text(self.visible_text_area, "")
        self._set_text(self.html_text_area, "")
        self._show_preview_message("表を選択するとここにプレビューが表示されます。")
        self._populate_tables([])
        self._update_export_buttons(table_exports_enabled=False, html_export_enabled=False)

    def _show_preview_message(self, message: str) -> None:
        self._render_preview_dataframe(pd.DataFrame())
        for item_id in self.preview_tree.get_children():
            self.preview_tree.delete(item_id)
        self.preview_tree.insert("", "end", values=(message,))
        self.table_summary_var.set("表を選択するとここに詳細が表示されます。")

    def _get_selected_table(self) -> TableResult | None:
        if self.current_result is None:
            return None

        selected = self.tables_tree.selection()
        if not selected:
            return None

        selected_id = selected[0]
        for table in self.current_result.tables:
            if str(table.index) == selected_id:
                return table
        return None

    def _suggest_filename(self, table: TableResult, extension: str) -> str:
        base_title = self.current_result.title if self.current_result else "table_export"
        base = f"{base_title}_{table.label}"
        return self._sanitize_filename(base, extension)

    def _sanitize_filename(self, base: str, extension: str) -> str:
        cleaned = re.sub(r"[\\/:*?\"<>|]+", "_", base)
        cleaned = re.sub(r"\s+", "_", cleaned).strip("._")
        cleaned = cleaned[:80] or "export"
        return f"{cleaned}{extension}"

    def _parse_timeout(self) -> float:
        raw_value = self.timeout_var.get().strip()
        if not raw_value:
            raise ScraperError("Timeoutを入力してください。")

        try:
            timeout = float(raw_value)
        except ValueError as exc:
            raise ScraperError("Timeoutは数値で入力してください。") from exc

        if timeout <= 0:
            raise ScraperError("Timeoutは0より大きい値にしてください。")
        return timeout

    def _set_loading_state(self, is_loading: bool) -> None:
        state = "disabled" if is_loading else "normal"
        self.fetch_button.configure(state=state)
        self.clear_button.configure(state=state)
        self.url_entry.configure(state=state)
        self.user_agent_entry.configure(state=state)
        self.timeout_entry.configure(state=state)

        if is_loading:
            self.progress.start(10)
        else:
            self.progress.stop()

    def _set_text(self, widget: ScrolledText, text: str) -> None:
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", text)
        widget.configure(state="disabled")

    def _update_export_buttons(self, table_exports_enabled: bool, html_export_enabled: bool) -> None:
        table_state = "normal" if table_exports_enabled else "disabled"
        html_state = "normal" if html_export_enabled else "disabled"
        self.csv_button.configure(state=table_state)
        self.excel_button.configure(state=table_state)
        self.json_button.configure(state=table_state)
        self.html_button.configure(state=html_state)

    def _set_status(self, message: str, tone: str) -> None:
        tones = {
            "info": {"bg": "#d9ebfb", "fg": "#103450"},
            "success": {"bg": "#dff4e6", "fg": "#184d2f"},
            "error": {"bg": "#ffe2de", "fg": "#7c1d17"},
        }
        colors = tones.get(tone, tones["info"])
        self.status_var.set(message)
        self.status_label.configure(bg=colors["bg"], fg=colors["fg"])

    def _handle_error(self, message: str) -> None:
        self._set_loading_state(False)
        self._set_status(message, tone="error")
        messagebox.showerror("取得エラー", message)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument("--demo-url", default="", help="App launch with the URL prefilled.")
    parser.add_argument(
        "--auto-fetch",
        action="store_true",
        help="Automatically start scraping after the window opens.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    app = WebScraperApp(initial_url=args.demo_url, auto_fetch=args.auto_fetch)
    app.mainloop()


if __name__ == "__main__":
    main()
