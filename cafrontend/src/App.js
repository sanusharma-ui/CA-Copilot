import React, { useState, useRef, useEffect, useCallback } from "react";
import { v4 as uuidv4 } from "uuid";
import "./Chat.css";

/**
 * CA Copilot Frontend (single-file App)
 * - Connects to CA-AI backend (FastAPI) you generated
 * - Upload TB / Bank statement / Book transactions
 * - Run 5 deterministic engines
 * - View latest reports
 * - Edit ledger mappings
 * - Chat with Groq LLM orchestrator (LLM calls tools internally)
 */

function App() {
  // ---------------------------
  // Session
  // ---------------------------
  const sessionId = useState(() => {
    let id = localStorage.getItem("caChatSessionId");
    if (!id) {
      id = uuidv4();
      localStorage.setItem("caChatSessionId", id);
    }
    return id;
  })[0];

  const backendUrl = process.env.REACT_APP_BACKEND_URL || "http://localhost:8000";

  // ---------------------------
  // Workspace state (Company + FY)
  // ---------------------------
  const [workspaceOpen, setWorkspaceOpen] = useState(false);
  const [activeTab, setActiveTab] = useState("workspace"); // workspace | upload | engines | reports | mappings

  const [companies, setCompanies] = useState([]);
  const [companiesLoading, setCompaniesLoading] = useState(false);
  const [selectedCompanyId, setSelectedCompanyId] = useState(localStorage.getItem("caSelectedCompanyId") || "");
  const [selectedCompanyName, setSelectedCompanyName] = useState(localStorage.getItem("caSelectedCompanyName") || "");
  const [newCompanyName, setNewCompanyName] = useState("");

  const [fy, setFy] = useState(localStorage.getItem("caSelectedFY") || "2024-25");

  // quick “data uploaded” flags (frontend-only)
  const [tbReady, setTbReady] = useState(false);
  const [bankReady, setBankReady] = useState(false);
  const [booksReady, setBooksReady] = useState(false);

  // ---------------------------
  // Engines + Reports
  // ---------------------------
  const [engineNames, setEngineNames] = useState([]);
  const [engineBusy, setEngineBusy] = useState(false);
  const [engineStatus, setEngineStatus] = useState({}); // {engineName: {ok, ts, msg}}

  const [reportEngine, setReportEngine] = useState("financials.generate");
  const [reportLoading, setReportLoading] = useState(false);
  const [reportData, setReportData] = useState(null);
  const [reportError, setReportError] = useState("");

  // ---------------------------
  // Mappings
  // ---------------------------
  const [mappingsLoading, setMappingsLoading] = useState(false);
  const [mappings, setMappings] = useState([]);
  const [mappingSearch, setMappingSearch] = useState("");
  const [mappingEdit, setMappingEdit] = useState({
    ledger_name: "",
    category: "",
    account_type: "expense",
    confidence: 1.0,
  });
  const [mappingMsg, setMappingMsg] = useState("");

  // ---------------------------
  // Uploads
  // ---------------------------
  const [tbFile, setTbFile] = useState(null);

  const [bankFile, setBankFile] = useState(null);
  const [bankAccountName, setBankAccountName] = useState("Bank");
  const [bankReplace, setBankReplace] = useState(true);

  const [booksFile, setBooksFile] = useState(null);
  const [booksAccountName, setBooksAccountName] = useState("Bank");
  const [booksReplace, setBooksReplace] = useState(true);

  const [uploadMsg, setUploadMsg] = useState("");

  // ---------------------------
  // Chat
  // ---------------------------
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);

  // Typing effect (client-side)
  const [typingResponse, setTypingResponse] = useState("");
  const [showCursor, setShowCursor] = useState(false);
  const typingBufferRef = useRef("");
  const typingTimeoutRef = useRef(null);
  const cursorIntervalRef = useRef(null);

  // UI
  const [isDarkMode, setIsDarkMode] = useState(false);
  const [welcomeTyping, setWelcomeTyping] = useState("");

  const messagesEndRef = useRef(null);
  const textareaRef = useRef(null);

  // Debug (show tool calls)
  const [showToolTrace, setShowToolTrace] = useState(false);
  const lastToolTraceRef = useRef([]);
  const lastRawRef = useRef("");

  // ---------------------------
  // Helpers
  // ---------------------------
  const apiFetch = async (path, options = {}) => {
    const url = `${backendUrl}${path}`;
    const headers = {
      ...(options.headers || {}),
      "x-user-id": sessionId,
    };
    const res = await fetch(url, { ...options, headers });
    const contentType = res.headers.get("content-type") || "";
    let data = null;
    if (contentType.includes("application/json")) data = await res.json();
    else data = await res.text();

    if (!res.ok) {
      const msg = typeof data === "string" ? data : data?.detail || data?.error || `HTTP ${res.status}`;
      throw new Error(msg);
    }
    return data;
  };

  const scrollToBottom = () => messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });

  const escapeHtml = (str) => {
    if (typeof str !== "string") return "";
    return str.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
  };

  const formatForHtml = (text) => {
    const safe = escapeHtml(text || "");
    return safe.replace(/\n/g, "<br/>");
  };

  const ensureContext = () => {
    if (!selectedCompanyId || !fy) {
      setMessages((prev) => [
        ...prev,
        {
          role: "assistant",
          content:
            "Pehle **Workspace** set kar le bhai 🙂\n\n" +
            "1) Company select/create karo\n" +
            "2) FY set karo (e.g., 2024-25)\n" +
            "3) Trial Balance + Bank statement upload karo\n\n" +
            "Top-right me **Workspace** button dabao.",
        },
      ]);
      return false;
    }
    return true;
  };

  const prettyJson = (obj) => {
    try {
      return JSON.stringify(obj, null, 2);
    } catch {
      return String(obj);
    }
  };

  // ---------------------------
  // Typing engine
  // ---------------------------
  const startTyping = useCallback(() => {
    if (typingTimeoutRef.current) return;

    const typeNext = () => {
      if (typingBufferRef.current === "") {
        if (typingTimeoutRef.current) {
          clearTimeout(typingTimeoutRef.current);
          typingTimeoutRef.current = null;
        }
        return;
      }

      const match = typingBufferRef.current.match(/^(\S+\s*)/);
      let nextPart = typingBufferRef.current;
      if (match) {
        nextPart = match[0];
        typingBufferRef.current = typingBufferRef.current.slice(nextPart.length);
      } else {
        typingBufferRef.current = "";
      }

      setTypingResponse((prev) => prev + nextPart);

      let delay = 55;
      if (nextPart.length > 10) delay = 90;
      else if (nextPart.length < 4) delay = 38;

      typingTimeoutRef.current = setTimeout(typeNext, delay);
    };

    typeNext();
  }, []);

  const clearTyping = useCallback(() => {
    if (typingTimeoutRef.current) {
      clearTimeout(typingTimeoutRef.current);
      typingTimeoutRef.current = null;
    }
    if (cursorIntervalRef.current) {
      clearInterval(cursorIntervalRef.current);
      cursorIntervalRef.current = null;
    }
    typingBufferRef.current = "";
    setTypingResponse("");
    setShowCursor(false);
  }, []);

  const animateAssistant = async (finalText, meta = null) => {
    clearTyping();
    setLoading(true);

    // push a typing "bubble" and then commit at end
    setTypingResponse("");
    typingBufferRef.current = finalText || "";

    startTyping();

    // Wait until typing buffer empties
    await new Promise((resolve) => {
      const timer = setInterval(() => {
        if (typingBufferRef.current === "" && typingTimeoutRef.current === null) {
          clearInterval(timer);
          resolve();
        }
      }, 60);
    });

    // commit assistant message
    setMessages((prev) => [...prev, { role: "assistant", content: finalText, meta }]);
    setLoading(false);
    setTypingResponse("");
  };

  // ---------------------------
  // Effects
  // ---------------------------
  useEffect(() => scrollToBottom(), [messages, typingResponse, welcomeTyping]);

  useEffect(() => {
    const textarea = textareaRef.current;
    if (textarea) {
      textarea.style.height = "auto";
      textarea.style.height = Math.min(textarea.scrollHeight, 140) + "px";
    }
  }, [input]);

  // Welcome typing (CA flavor)
  useEffect(() => {
    if (messages.length === 0 && welcomeTyping === "") {
      const welcomeMessage =
        "Hello — I'm **CA Copilot**, your AI Chartered Accountant assistant.\n\n" +
        "✅ I can draft P&L / Balance Sheet (from your Trial Balance)\n" +
        "✅ Bank vs Books reconciliation (if you upload both files)\n" +
        "✅ Flags & checks (red flags, unusual entries)\n" +
        "✅ KPIs & insights\n\n" +
        "Start here: click **Workspace** (top right) → select company + FY → upload files.\n\n" +
        "Fir bas pucho: “FY 2024-25 ka profit kitna hai?”";
      let index = 0;
      const timer = setInterval(() => {
        if (index < welcomeMessage.length) {
          setWelcomeTyping((prev) => prev + welcomeMessage.charAt(index));
          index++;
        } else {
          clearInterval(timer);
        }
      }, 18);
      return () => clearInterval(timer);
    }
  }, [messages.length, welcomeTyping]);

  useEffect(() => {
    if (loading || typingResponse) {
      setShowCursor(true);
      cursorIntervalRef.current = setInterval(() => setShowCursor((prev) => !prev), 480);
    } else {
      setShowCursor(false);
    }
    return () => {
      if (cursorIntervalRef.current) clearInterval(cursorIntervalRef.current);
    };
  }, [loading, typingResponse]);

  // Load companies + engines on first render
  useEffect(() => {
    (async () => {
      try {
        await refreshCompanies();
      } catch {}
      try {
        await refreshEngineList();
      } catch {}
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Persist selection
  useEffect(() => {
    localStorage.setItem("caSelectedCompanyId", selectedCompanyId || "");
    localStorage.setItem("caSelectedCompanyName", selectedCompanyName || "");
    localStorage.setItem("caSelectedFY", fy || "");
  }, [selectedCompanyId, selectedCompanyName, fy]);

  // ---------------------------
  // Workspace / Modal actions
  // ---------------------------
  const openWorkspace = () => {
    setWorkspaceOpen(true);
    setUploadMsg("");
    setMappingMsg("");
  };

  const closeWorkspace = () => {
    setWorkspaceOpen(false);
    setReportError("");
  };

  const refreshCompanies = async () => {
    setCompaniesLoading(true);
    try {
      const res = await apiFetch("/companies", { method: "GET" });
      const list = res?.data || [];
      setCompanies(list);

      // If selection is empty but companies exist, auto-select first
      if (!selectedCompanyId && list.length > 0) {
        setSelectedCompanyId(list[0].id);
        setSelectedCompanyName(list[0].name || "");
      } else {
        // sync name if id exists
        const found = list.find((c) => c.id === selectedCompanyId);
        if (found) setSelectedCompanyName(found.name || "");
      }
    } finally {
      setCompaniesLoading(false);
    }
  };

  const createCompany = async () => {
    const name = (newCompanyName || "").trim();
    if (!name) return;
    const res = await apiFetch("/companies", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    });
    const c = res?.data;
    setNewCompanyName("");
    await refreshCompanies();
    if (c?.id) {
      setSelectedCompanyId(c.id);
      setSelectedCompanyName(c.name || name);
    }
  };

  const refreshEngineList = async () => {
    const res = await apiFetch("/engine/list", { method: "GET" });
    setEngineNames(res?.data?.engines || []);
  };

  // ---------------------------
  // Upload handlers
  // ---------------------------
  const uploadTrialBalance = async () => {
    setUploadMsg("");
    if (!ensureContext()) return;
    if (!tbFile) return setUploadMsg("Trial Balance CSV select karo.");

    const form = new FormData();
    form.append("company_id", selectedCompanyId);
    form.append("fy", fy);
    form.append("file", tbFile);

    try {
      const res = await apiFetch("/ingest/trial-balance", { method: "POST", body: form });
      const w = res?.data?.warnings || [];
      setUploadMsg(`✅ Trial Balance uploaded. inserted=${res?.data?.inserted} updated=${res?.data?.updated}${w.length ? " | warnings: " + w.join("; ") : ""}`);
      setTbReady(true);
    } catch (e) {
      setUploadMsg(`⚠️ TB upload failed: ${e.message}`);
    }
  };

  const uploadBank = async () => {
    setUploadMsg("");
    if (!ensureContext()) return;
    if (!bankFile) return setUploadMsg("Bank statement CSV select karo.");

    const form = new FormData();
    form.append("company_id", selectedCompanyId);
    form.append("fy", fy);
    form.append("account_name", bankAccountName || "Bank");
    form.append("replace", String(!!bankReplace));
    form.append("file", bankFile);

    try {
      const res = await apiFetch("/ingest/bank-statement", { method: "POST", body: form });
      setUploadMsg(`✅ Bank statement uploaded. inserted=${res?.data?.inserted} cleared=${res?.data?.cleared}`);
      setBankReady(true);
    } catch (e) {
      setUploadMsg(`⚠️ Bank upload failed: ${e.message}`);
    }
  };

  const uploadBooks = async () => {
    setUploadMsg("");
    if (!ensureContext()) return;
    if (!booksFile) return setUploadMsg("Books transactions CSV select karo.");

    const form = new FormData();
    form.append("company_id", selectedCompanyId);
    form.append("fy", fy);
    form.append("account_name", booksAccountName || "Bank");
    form.append("replace", String(!!booksReplace));
    form.append("file", booksFile);

    try {
      const res = await apiFetch("/ingest/book-transactions", { method: "POST", body: form });
      setUploadMsg(`✅ Books transactions uploaded. inserted=${res?.data?.inserted} cleared=${res?.data?.cleared}`);
      setBooksReady(true);
    } catch (e) {
      setUploadMsg(`⚠️ Books upload failed: ${e.message}`);
    }
  };

  // ---------------------------
  // Engines + Reports
  // ---------------------------
  const runEngine = async (engineName, params = {}) => {
    if (!ensureContext()) return;
    setEngineBusy(true);
    setEngineStatus((prev) => ({ ...prev, [engineName]: { ok: null, ts: Date.now(), msg: "Running…" } }));

    try {
      const res = await apiFetch("/engine/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ company_id: selectedCompanyId, fy, engine_name: engineName, params }),
      });

      if (!res?.ok) {
        setEngineStatus((prev) => ({
          ...prev,
          [engineName]: { ok: false, ts: Date.now(), msg: res?.error || "Failed" },
        }));
        return;
      }

      setEngineStatus((prev) => ({
        ...prev,
        [engineName]: {
          ok: true,
          ts: Date.now(),
          msg: "Done ✅",
        },
      }));
    } catch (e) {
      setEngineStatus((prev) => ({
        ...prev,
        [engineName]: { ok: false, ts: Date.now(), msg: e.message || "Failed" },
      }));
    } finally {
      setEngineBusy(false);
    }
  };

  const runAllEngines = async () => {
    // sensible order
    const order = [
      "normalization.run",
      "recon.bank_vs_books",
      "financials.generate",
      "rules.checks",
      "analytics.kpis",
    ];
    for (const en of order) {
      // eslint-disable-next-line no-await-in-loop
      await runEngine(en);
    }
  };

  const fetchLatestReport = async () => {
    setReportError("");
    if (!ensureContext()) return;
    if (!reportEngine) return;

    setReportLoading(true);
    setReportData(null);

    try {
      const q = new URLSearchParams({
        company_id: selectedCompanyId,
        fy,
        engine_name: reportEngine,
      });
      const res = await apiFetch(`/reports/latest?${q.toString()}`, { method: "GET" });
      if (!res?.ok) {
        setReportError(res?.error || "No report");
        return;
      }
      setReportData(res?.data || null);
    } catch (e) {
      setReportError(e.message || "Failed to load report");
    } finally {
      setReportLoading(false);
    }
  };

  // ---------------------------
  // Mappings
  // ---------------------------
  const loadMappings = async () => {
    setMappingMsg("");
    if (!selectedCompanyId) return;
    setMappingsLoading(true);
    try {
      const q = new URLSearchParams({ company_id: selectedCompanyId });
      const res = await apiFetch(`/mappings?${q.toString()}`, { method: "GET" });
      setMappings(res?.data || []);
    } catch (e) {
      setMappings([]);
      setMappingMsg(`⚠️ Could not load mappings: ${e.message}`);
    } finally {
      setMappingsLoading(false);
    }
  };

  const saveMapping = async () => {
    setMappingMsg("");
    if (!selectedCompanyId) return;

    const payload = {
      company_id: selectedCompanyId,
      ledger_name: mappingEdit.ledger_name,
      category: mappingEdit.category,
      account_type: mappingEdit.account_type,
      confidence: Number(mappingEdit.confidence || 1.0),
      updated_by: "frontend",
    };

    if (!payload.ledger_name?.trim()) return setMappingMsg("Ledger name required.");
    if (!payload.category?.trim()) return setMappingMsg("Category required.");
    if (!payload.account_type?.trim()) return setMappingMsg("Account type required.");

    try {
      await apiFetch("/mappings/update", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      setMappingMsg("✅ Mapping saved.");
      setMappingEdit({ ledger_name: "", category: "", account_type: "expense", confidence: 1.0 });
      await loadMappings();
    } catch (e) {
      setMappingMsg(`⚠️ Save failed: ${e.message}`);
    }
  };

  // Auto-load mappings when tab opens
  useEffect(() => {
    if (workspaceOpen && activeTab === "mappings") loadMappings();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [workspaceOpen, activeTab]);

  // ---------------------------
  // Chat send
  // ---------------------------
  const sendMessage = async () => {
    const text = (input || "").trim();
    if (!text) return;

    clearTyping();

    // show user bubble
    setMessages((prev) => [...prev, { role: "user", content: text }]);
    setInput("");

    if (!ensureContext()) return;

    try {
      setLoading(true);
      lastToolTraceRef.current = [];
      lastRawRef.current = "";

      const res = await apiFetch("/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message: text,
          company_id: selectedCompanyId,
          fy,
          language: null,
        }),
      });

      const answer = res?.data?.answer || "…";
      const dbg = res?.data?.debug || {};
      lastToolTraceRef.current = dbg?.tool_trace || [];
      lastRawRef.current = dbg?.last_raw || "";

      await animateAssistant(answer, { tool_trace: lastToolTraceRef.current });

    } catch (e) {
      setLoading(false);
      setMessages((prev) => [
        ...prev,
        { role: "assistant", content: `⚠️ Backend error: ${e.message || ""}` },
      ]);
    }
  };

  const onKeyDown = (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendMessage();
    }
  };

  const toggleDarkMode = () => setIsDarkMode((prev) => !prev);

  // UI: status pill
  const lastStatus = (() => {
    if (loading) return { label: "Calculating…", kind: "info" };
    const readyScore = [tbReady, bankReady, booksReady].filter(Boolean).length;
    if (readyScore >= 2) return { label: "Data ready", kind: "info" };
    if (readyScore === 1) return { label: "Partial data", kind: "warn" };
    return { label: "Setup needed", kind: "neutral" };
  })();

  const missingContext = !selectedCompanyId || !fy;

  return (
    <div className={`app ${isDarkMode ? "dark" : ""}`}>
      <header className="header">
        <div className="header-content">
          <div className="header-avatar">₹</div>

          <div className="header-left">
            <div className="header-title-row">
              <h1 className="header-title">CA Copilot — AI Accountant</h1>
              <span className={`status-pill ${lastStatus.kind}`}>{lastStatus.label}</span>
            </div>
            <div className="header-subtitle">
              Deterministic engines • Tool-calling LLM • Audit-friendly outputs
            </div>
          </div>

          <div className="header-actions">
            <button onClick={openWorkspace} className="btn btn-primary" title="Workspace (Company, FY, Uploads)">
              Workspace
            </button>
            <button
              onClick={() => setShowToolTrace((p) => !p)}
              className="btn btn-ghost"
              title="Toggle tool trace"
            >
              Tools
            </button>
            <button
              onClick={toggleDarkMode}
              className="btn btn-ghost"
              title={isDarkMode ? "Light mode" : "Dark mode"}
            >
              {isDarkMode ? "☀️" : "🌙"}
            </button>
          </div>
        </div>
      </header>

      {missingContext && (
        <div className="banner">
          <strong>⚠️ Workspace not set</strong> — Select a company + FY from <b>Workspace</b> to start.
        </div>
      )}

      <main className="main">
        <div className="chat-messages">
          {messages.length === 0 && welcomeTyping !== "" && (
            <div className="welcome-message">
              <div className="welcome-avatar">₹</div>
              <div className="welcome-content">
                <p className="welcome-text" dangerouslySetInnerHTML={{ __html: formatForHtml(welcomeTyping) }} />
              </div>
            </div>
          )}

          {messages.map((msg, i) => (
            <div key={i} className={`message-wrapper ${msg.role}`}>
              <div className={`message ${msg.role}`}>
                <div className={`avatar ${msg.role}`}>{msg.role === "user" ? "U" : "CA"}</div>
                <div className="message-content">
                  <p dangerouslySetInnerHTML={{ __html: formatForHtml(String(msg.content || "")) }} />
                  {msg.role === "assistant" && msg.meta?.tool_trace && msg.meta.tool_trace.length > 0 && (
                    <details className="tool-trace">
                      <summary>Tools used ({msg.meta.tool_trace.length})</summary>
                      <div className="tool-trace-body">
                        {msg.meta.tool_trace.map((t, idx) => (
                          <div className="tool-trace-item" key={`${idx}-${t.tool}`}>
                            <div className="tool-trace-line">
                              <span className={`tool-badge ${t.result_ok ? "ok" : "bad"}`}>
                                {t.result_ok ? "OK" : "ERR"}
                              </span>
                              <b>{t.tool}</b>
                            </div>
                            <div className="tool-trace-args">
                              <code>{prettyJson(t.args)}</code>
                            </div>
                          </div>
                        ))}
                      </div>
                    </details>
                  )}
                </div>
              </div>
            </div>
          ))}

          {(loading || typingResponse) && (
            <div className="message-wrapper assistant">
              <div className="message assistant">
                <div className="avatar assistant">CA</div>
                <div className="message-content typing-message">
                  {loading && !typingResponse && (
                    <div className="typing-indicator">
                      <span className="dot" />
                      <span className="dot" />
                      <span className="dot" />
                    </div>
                  )}

                  {typingResponse && (
                    <>
                      <p dangerouslySetInnerHTML={{ __html: formatForHtml(typingResponse) }} />
                      {showCursor && <span className="blinking-cursor">|</span>}
                    </>
                  )}
                </div>
              </div>
            </div>
          )}

          <div ref={messagesEndRef} />
        </div>

        {showToolTrace && (
          <aside className="sidepanel">
            <div className="sidepanel-header">
              <div>
                <div className="sidepanel-title">Tool Trace</div>
                <div className="sidepanel-subtitle">LLM ke engine/db calls (debug)</div>
              </div>
              <button className="btn btn-ghost" onClick={() => setShowToolTrace(false)} aria-label="Close">
                ✕
              </button>
            </div>

            <div className="sidepanel-body">
              {lastToolTraceRef.current?.length ? (
                lastToolTraceRef.current.map((t, idx) => (
                  <div className="trace-card" key={`${idx}-${t.tool}`}>
                    <div className="trace-top">
                      <span className={`tool-badge ${t.result_ok ? "ok" : "bad"}`}>
                        {t.result_ok ? "OK" : "ERR"}
                      </span>
                      <div className="trace-tool">{t.tool}</div>
                    </div>
                    <div className="trace-args">
                      <code>{prettyJson(t.args)}</code>
                    </div>
                  </div>
                ))
              ) : (
                <div className="muted">
                  Abhi koi tool trace nahi. Chat me ek question pucho jisme numbers chahiye 🙂
                </div>
              )}

              {lastRawRef.current ? (
                <>
                  <div className="sidepanel-divider" />
                  <div className="muted">Last raw model output:</div>
                  <pre className="raw-box">{String(lastRawRef.current || "").slice(0, 2500)}</pre>
                </>
              ) : null}
            </div>
          </aside>
        )}
      </main>

      <div className="input-area">
        <div className="input-wrapper">
          <textarea
            ref={textareaRef}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={onKeyDown}
            placeholder="Ask: 'Profit kitna hai?', 'Bank mismatch dikhao', 'Top red flags kya hain?'"
            disabled={loading}
            className="input-field"
            rows={1}
          />

          <button
            onClick={sendMessage}
            disabled={loading || !input.trim()}
            className="send-btn"
            title="Send"
          >
            <span className="send-icon">→</span>
          </button>
        </div>

        <div className="disclaimer">
          <span className="disclaimer-strong">Note:</span> This is an accounting assistant. Outputs are drafts and should
          be reviewed by a qualified professional before filing or signing.
        </div>
      </div>

      <footer className="footer">
        <p>
          Built by <strong>Sanu Sharma</strong> · CA Copilot demo · Backend: FastAPI + SQLite + Groq
        </p>
      </footer>

      {/* Workspace Modal */}
      {workspaceOpen && (
        <div className="modal-overlay" onMouseDown={closeWorkspace}>
          <div className="modal modal-wide" onMouseDown={(e) => e.stopPropagation()}>
            <div className="modal-header">
              <div>
                <div className="modal-title">Workspace</div>
                <div className="modal-subtitle">Company • FY • Uploads • Engines • Reports • Mappings</div>
              </div>
              <button className="btn btn-ghost" onClick={closeWorkspace} aria-label="Close">
                ✕
              </button>
            </div>

            <div className="tabs">
              {[
                ["workspace", "Workspace"],
                ["upload", "Uploads"],
                ["engines", "Engines"],
                ["reports", "Reports"],
                ["mappings", "Mappings"],
              ].map(([key, label]) => (
                <button
                  key={key}
                  className={`tab ${activeTab === key ? "active" : ""}`}
                  onClick={() => setActiveTab(key)}
                >
                  {label}
                </button>
              ))}
            </div>

            <div className="modal-body">
              {/* Workspace tab */}
              {activeTab === "workspace" && (
                <div className="stack">
                  <div className="section-title">Company</div>

                  <div className="form-grid">
                    <div className="form-field">
                      <label>Select company</label>
                      <select
                        value={selectedCompanyId}
                        onChange={(e) => {
                          const id = e.target.value;
                          setSelectedCompanyId(id);
                          const found = companies.find((c) => c.id === id);
                          setSelectedCompanyName(found?.name || "");
                        }}
                      >
                        <option value="">— Select —</option>
                        {companies.map((c) => (
                          <option key={c.id} value={c.id}>
                            {c.name} ({c.id.slice(0, 6)}…)
                          </option>
                        ))}
                      </select>
                      <div className="row gap">
                        <button className="btn btn-ghost" onClick={refreshCompanies} disabled={companiesLoading}>
                          {companiesLoading ? "Refreshing…" : "Refresh"}
                        </button>
                      </div>
                    </div>

                    <div className="form-field">
                      <label>Create new company</label>
                      <input
                        value={newCompanyName}
                        onChange={(e) => setNewCompanyName(e.target.value)}
                        placeholder="e.g., Sharma Traders"
                      />
                      <button className="btn btn-primary" onClick={createCompany} disabled={!newCompanyName.trim()}>
                        Create
                      </button>
                    </div>
                  </div>

                  <div className="section-title">Financial Year</div>
                  <div className="form-grid">
                    <div className="form-field">
                      <label>FY (string)</label>
                      <input value={fy} onChange={(e) => setFy(e.target.value)} placeholder="2024-25" />
                      <div className="muted">Tip: FY format backend strict nahi, but keep consistent.</div>
                    </div>
                    <div className="kv">
                      <div className="kv-item">
                        <div className="kv-k">Selected</div>
                        <div className="kv-v">{selectedCompanyName ? `${selectedCompanyName}` : "—"}</div>
                      </div>
                      <div className="kv-item">
                        <div className="kv-k">Company ID</div>
                        <div className="kv-v">{selectedCompanyId || "—"}</div>
                      </div>
                      <div className="kv-item">
                        <div className="kv-k">FY</div>
                        <div className="kv-v">{fy || "—"}</div>
                      </div>
                    </div>
                  </div>

                  <div className="section-title">Quick actions</div>
                  <div className="row gap wrap">
                    <button className="btn btn-primary" onClick={() => setActiveTab("upload")}>
                      Upload data
                    </button>
                    <button className="btn btn-ghost" onClick={() => setActiveTab("engines")}>
                      Run engines
                    </button>
                    <button className="btn btn-ghost" onClick={() => setActiveTab("reports")}>
                      View reports
                    </button>
                  </div>
                </div>
              )}

              {/* Uploads tab */}
              {activeTab === "upload" && (
                <div className="stack">
                  <div className="section-title">Uploads</div>
                  <div className="muted">
                    Minimum: <b>Trial Balance</b>. Better: TB + Bank + Books transactions (reconciliation).
                  </div>

                  <div className="upload-grid">
                    <div className="upload-card">
                      <div className="upload-title">Trial Balance (CSV)</div>
                      <div className="upload-sub">/ingest/trial-balance</div>
                      <input
                        type="file"
                        accept=".csv,text/csv"
                        onChange={(e) => setTbFile(e.target.files?.[0] || null)}
                      />
                      <button className="btn btn-primary" onClick={uploadTrialBalance} disabled={!tbFile}>
                        Upload TB
                      </button>
                      <div className={`ready-pill ${tbReady ? "ready" : ""}`}>
                        {tbReady ? "Ready ✅" : "Not uploaded"}
                      </div>
                    </div>

                    <div className="upload-card">
                      <div className="upload-title">Bank Statement (CSV)</div>
                      <div className="upload-sub">/ingest/bank-statement</div>
                      <input
                        type="file"
                        accept=".csv,text/csv"
                        onChange={(e) => setBankFile(e.target.files?.[0] || null)}
                      />
                      <div className="row gap">
                        <input
                          value={bankAccountName}
                          onChange={(e) => setBankAccountName(e.target.value)}
                          placeholder="Account name (Bank)"
                        />
                        <label className="check">
                          <input
                            type="checkbox"
                            checked={bankReplace}
                            onChange={(e) => setBankReplace(e.target.checked)}
                          />
                          Replace
                        </label>
                      </div>
                      <button className="btn btn-primary" onClick={uploadBank} disabled={!bankFile}>
                        Upload Bank
                      </button>
                      <div className={`ready-pill ${bankReady ? "ready" : ""}`}>
                        {bankReady ? "Ready ✅" : "Not uploaded"}
                      </div>
                    </div>

                    <div className="upload-card">
                      <div className="upload-title">Books Transactions (CSV)</div>
                      <div className="upload-sub">/ingest/book-transactions</div>
                      <input
                        type="file"
                        accept=".csv,text/csv"
                        onChange={(e) => setBooksFile(e.target.files?.[0] || null)}
                      />
                      <div className="row gap">
                        <input
                          value={booksAccountName}
                          onChange={(e) => setBooksAccountName(e.target.value)}
                          placeholder="Account name (Bank)"
                        />
                        <label className="check">
                          <input
                            type="checkbox"
                            checked={booksReplace}
                            onChange={(e) => setBooksReplace(e.target.checked)}
                          />
                          Replace
                        </label>
                      </div>
                      <button className="btn btn-primary" onClick={uploadBooks} disabled={!booksFile}>
                        Upload Books
                      </button>
                      <div className={`ready-pill ${booksReady ? "ready" : ""}`}>
                        {booksReady ? "Ready ✅" : "Not uploaded"}
                      </div>
                    </div>
                  </div>

                  {uploadMsg && <div className="info-box">{uploadMsg}</div>}

                  <div className="row gap wrap">
                    <button className="btn btn-ghost" onClick={() => runEngine("normalization.run")} disabled={engineBusy}>
                      Run Normalization
                    </button>
                    <button className="btn btn-primary" onClick={() => setActiveTab("engines")}>
                      Go to Engines
                    </button>
                  </div>
                </div>
              )}

              {/* Engines tab */}
              {activeTab === "engines" && (
                <div className="stack">
                  <div className="section-title">Engines</div>
                  <div className="muted">
                    Deterministic engines = repeatable results. LLM numbers guess nahi karta—ye engines calculate karte hain.
                  </div>

                  <div className="row gap wrap">
                    <button className="btn btn-ghost" onClick={refreshEngineList}>Refresh engine list</button>
                    <button className="btn btn-primary" onClick={runAllEngines} disabled={engineBusy}>
                      {engineBusy ? "Running…" : "Run all (recommended)"}
                    </button>
                  </div>

                  <div className="engine-grid">
                    {(engineNames.length ? engineNames : [
                      "normalization.run",
                      "recon.bank_vs_books",
                      "financials.generate",
                      "rules.checks",
                      "analytics.kpis",
                    ]).map((en) => {
                      const st = engineStatus[en];
                      return (
                        <div className="engine-card" key={en}>
                          <div className="engine-name">{en}</div>
                          <div className="engine-desc">
                            {en.includes("normalization") && "COA mapping + TB validation"}
                            {en.includes("recon") && "Bank vs books matching"}
                            {en.includes("financials") && "P&L + Balance Sheet"}
                            {en.includes("rules") && "Red flags + queries"}
                            {en.includes("analytics") && "KPIs + trends"}
                          </div>
                          <div className="row gap wrap">
                            <button className="btn btn-primary" onClick={() => runEngine(en)} disabled={engineBusy}>
                              Run
                            </button>
                            <button className="btn btn-ghost" onClick={() => { setReportEngine(en); setActiveTab("reports"); }}>
                              View report
                            </button>
                          </div>
                          <div className={`engine-pill ${st?.ok === true ? "ok" : st?.ok === false ? "bad" : ""}`}>
                            {st?.msg || "—"}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}

              {/* Reports tab */}
              {activeTab === "reports" && (
                <div className="stack">
                  <div className="section-title">Reports</div>
                  <div className="row gap wrap">
                    <div className="form-field" style={{ minWidth: 280 }}>
                      <label>Engine report</label>
                      <select value={reportEngine} onChange={(e) => setReportEngine(e.target.value)}>
                        {(engineNames.length ? engineNames : [
                          "normalization.run",
                          "recon.bank_vs_books",
                          "financials.generate",
                          "rules.checks",
                          "analytics.kpis",
                        ]).map((en) => (
                          <option key={en} value={en}>
                            {en}
                          </option>
                        ))}
                      </select>
                    </div>

                    <button className="btn btn-primary" onClick={fetchLatestReport} disabled={reportLoading}>
                      {reportLoading ? "Loading…" : "Fetch latest"}
                    </button>
                  </div>

                  {reportError && <div className="error-box">⚠️ {reportError}</div>}

                  {reportData && (
                    <div className="report-box">
                      <div className="report-head">
                        <div>
                          <div className="report-title">{reportData.engine_name}</div>
                          <div className="report-sub">
                            Company: {selectedCompanyName || selectedCompanyId} • FY: {fy} • Created: {reportData.created_at}
                          </div>
                        </div>
                      </div>

                      {/* Friendly summary for financials */}
                      {reportData.engine_name === "financials.generate" && reportData.output && (
                        <div className="report-summary">
                          <div className="summary-card">
                            <div className="summary-k">Net Profit</div>
                            <div className="summary-v">{reportData.output?.pnl?.net_profit ?? "—"}</div>
                          </div>
                          <div className="summary-card">
                            <div className="summary-k">Total Income</div>
                            <div className="summary-v">{reportData.output?.pnl?.total_income ?? "—"}</div>
                          </div>
                          <div className="summary-card">
                            <div className="summary-k">Total Expense</div>
                            <div className="summary-v">{reportData.output?.pnl?.total_expense ?? "—"}</div>
                          </div>
                          <div className="summary-card">
                            <div className="summary-k">Assets</div>
                            <div className="summary-v">{reportData.output?.balance_sheet?.total_assets ?? "—"}</div>
                          </div>
                          <div className="summary-card">
                            <div className="summary-k">Liabilities</div>
                            <div className="summary-v">{reportData.output?.balance_sheet?.total_liabilities ?? "—"}</div>
                          </div>
                        </div>
                      )}

                      {/* JSON view */}
                      <pre className="json-box">{prettyJson(reportData.output)}</pre>
                    </div>
                  )}

                  <div className="muted">
                    Tip: Engines run nahi hue toh “No report found” aayega. Pehle Engines tab se run kar lo.
                  </div>
                </div>
              )}

              {/* Mappings tab */}
              {activeTab === "mappings" && (
                <div className="stack">
                  <div className="section-title">Ledger Mappings</div>
                  <div className="muted">
                    Ye mapping Normalization engine ko help karti hai (ledger → category/type). Manual override allowed.
                  </div>

                  <div className="row gap wrap">
                    <button className="btn btn-ghost" onClick={loadMappings} disabled={mappingsLoading}>
                      {mappingsLoading ? "Loading…" : "Refresh mappings"}
                    </button>
                    <input
                      className="search"
                      value={mappingSearch}
                      onChange={(e) => setMappingSearch(e.target.value)}
                      placeholder="Search ledger…"
                    />
                  </div>

                  <div className="mapping-editor">
                    <div className="form-grid">
                      <div className="form-field">
                        <label>Ledger name</label>
                        <input
                          value={mappingEdit.ledger_name}
                          onChange={(e) => setMappingEdit((p) => ({ ...p, ledger_name: e.target.value }))}
                          placeholder="e.g., Travelling Exp"
                        />
                      </div>
                      <div className="form-field">
                        <label>Category</label>
                        <input
                          value={mappingEdit.category}
                          onChange={(e) => setMappingEdit((p) => ({ ...p, category: e.target.value }))}
                          placeholder="e.g., Travel & Conveyance"
                        />
                      </div>
                      <div className="form-field">
                        <label>Account type</label>
                        <select
                          value={mappingEdit.account_type}
                          onChange={(e) => setMappingEdit((p) => ({ ...p, account_type: e.target.value }))}
                        >
                          <option value="asset">asset</option>
                          <option value="liability">liability</option>
                          <option value="income">income</option>
                          <option value="expense">expense</option>
                        </select>
                      </div>
                      <div className="form-field">
                        <label>Confidence</label>
                        <input
                          type="number"
                          step="0.01"
                          value={mappingEdit.confidence}
                          onChange={(e) => setMappingEdit((p) => ({ ...p, confidence: e.target.value }))}
                        />
                      </div>
                    </div>

                    <div className="row gap wrap">
                      <button className="btn btn-primary" onClick={saveMapping}>
                        Save mapping
                      </button>
                      {mappingMsg && <div className="muted">{mappingMsg}</div>}
                    </div>
                  </div>

                  <div className="table">
                    <div className="table-head">
                      <div>Ledger</div>
                      <div>Category</div>
                      <div>Type</div>
                      <div>Confidence</div>
                    </div>

                    {(mappings || [])
                      .filter((m) => {
                        const q = (mappingSearch || "").toLowerCase();
                        if (!q) return true;
                        return (
                          String(m.ledger_name || "").toLowerCase().includes(q) ||
                          String(m.category || "").toLowerCase().includes(q)
                        );
                      })
                      .slice(0, 120)
                      .map((m, idx) => (
                        <button
                          key={`${m.ledger_name}-${idx}`}
                          className="table-row"
                          onClick={() =>
                            setMappingEdit({
                              ledger_name: m.ledger_name || "",
                              category: m.category || "",
                              account_type: m.account_type || "expense",
                              confidence: m.confidence ?? 1.0,
                            })
                          }
                        >
                          <div className="cell">{m.ledger_name}</div>
                          <div className="cell">{m.category}</div>
                          <div className="cell">{m.account_type}</div>
                          <div className="cell">{Number(m.confidence ?? 1).toFixed(2)}</div>
                        </button>
                      ))}

                    {!mappingsLoading && (!mappings || mappings.length === 0) && (
                      <div className="muted">No mappings yet. Run normalization engine to auto-generate some.</div>
                    )}
                  </div>
                </div>
              )}
            </div>

            <div className="modal-footer">
              <div className="triage-note">
                Data:{" "}
                <strong>
                  {tbReady ? "TB✅ " : "TB— "}
                  {bankReady ? "Bank✅ " : "Bank— "}
                  {booksReady ? "Books✅" : "Books—"}
                </strong>
              </div>
              <button className="btn btn-ghost" onClick={closeWorkspace}>
                Close
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export default App;
