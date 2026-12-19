import { useEffect, useState } from "react";
import axios from "axios";
import "./App.css";

// Public Projects page: every visible project with its environment links,
// version and remarks. Read-only; data comes from GET /api/home/.

// -- Brand Logo --
function TresvanceLogo({ size = 22, light = false }) {
  const textColor = light ? "#0f172a" : "#fff";
  const vColor = light ? "#0284c7" : "#29ABE2";
  return (
    <svg width={size * 4.5} height={size} viewBox="0 0 180 40" fill="none" style={{ cursor: "pointer" }}>
      <text x="0" y="30" fontFamily="'Helvetica Neue',Arial,sans-serif" fontSize="30" fontWeight="300" fill={textColor}>tres</text>
      <text x="62" y="30" fontFamily="'Helvetica Neue',Arial,sans-serif" fontSize="30" fontWeight="700" fill={vColor}>v</text>
      <text x="80" y="30" fontFamily="'Helvetica Neue',Arial,sans-serif" fontSize="30" fontWeight="300" fill={textColor}>ance</text>
    </svg>
  );
}

const getEnvBadgeInfo = (env = "", title = "") => {
  const e = (env || "").toLowerCase();
  const t = (title || "").toLowerCase();

  if (e === "prod" || t.includes("prod") || t.includes("live")) {
    return {
      bg: "#f0fdfa",
      border: "#99f6e4",
      text: "#0f766e",
      dot: "#0d9488",
      icon: "",
      label: "Live / Production"
    };
  }
  if (e === "test" || t.includes("test") || t.includes("qa")) {
    return {
      bg: "#fffbeb",
      border: "#fde68a",
      text: "#b45309",
      dot: "#d97706",
      icon: "",
      label: "Test Server"
    };
  }
  if (e === "dev" || t.includes("dev") || t.includes("local")) {
    return {
      bg: "#f0f9ff",
      border: "#bae6fd",
      text: "#0369a1",
      dot: "#0284c7",
      icon: "",
      label: "Development"
    };
  }
  if (e === "staging" || t.includes("staging")) {
    return {
      bg: "#f5f3ff",
      border: "#ddd6fe",
      text: "#6d28d9",
      dot: "#7c3aed",
      icon: "",
      label: "Staging"
    };
  }
  return {
    bg: "#f8fafc",
    border: "#cbd5e1",
    text: "#475569",
    dot: "#64748b",
    icon: "",
    label: "Link"
  };
};

const getShortLabel = (title = "", env = "") => {
  const t = (title || "").trim();
  const lower = t.toLowerCase();
  const e = (env || "").toLowerCase();

  if (lower.includes("live") || lower.includes("prod") || e === "prod") return "Live";
  if (lower.includes("test") || lower.includes("qa") || e === "test") return "Test";
  if (lower.includes("dev") || lower.includes("local") || e === "dev") return "Dev";
  if (lower.includes("staging") || e === "staging") return "Stage";
  if (t.length > 9) return t.substring(0, 8) + "m…";
  return t || "Link";
};

export default function App() {
  const [projects, setProjects] = useState([]);
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState("");
  const [remarksModalText, setRemarksModalText] = useState(null);

  // Progressive Web App (PWA) states
  const [deferredPrompt, setDeferredPrompt] = useState(null);
  const [isStandalone, setIsStandalone] = useState(() =>
    typeof window !== "undefined" && (window.matchMedia("(display-mode: standalone)").matches || window.navigator.standalone === true)
  );
  const [isOnline, setIsOnline] = useState(typeof navigator !== "undefined" ? navigator.onLine : true);

  useEffect(() => {
    // Forget the old PM Dashboard login state saved by earlier versions.
    ["app_view", "admin_authenticated", "admin_logged_in_name"].forEach(k => localStorage.removeItem(k));

    axios.get("/api/home/")
      .then(res => setProjects(Array.isArray(res.data) ? res.data : []))
      .catch(err => console.error("Could not load projects:", err))
      .finally(() => setLoading(false));

    const handleBeforeInstall = (e) => {
      e.preventDefault();
      setDeferredPrompt(e);
    };

    const handleAppInstalled = () => {
      setDeferredPrompt(null);
      setIsStandalone(true);
    };

    const handleOnline = () => setIsOnline(true);
    const handleOffline = () => setIsOnline(false);

    window.addEventListener("beforeinstallprompt", handleBeforeInstall);
    window.addEventListener("appinstalled", handleAppInstalled);
    window.addEventListener("online", handleOnline);
    window.addEventListener("offline", handleOffline);

    return () => {
      window.removeEventListener("beforeinstallprompt", handleBeforeInstall);
      window.removeEventListener("appinstalled", handleAppInstalled);
      window.removeEventListener("online", handleOnline);
      window.removeEventListener("offline", handleOffline);
    };
  }, []);

  const handleInstallPwa = async () => {
    if (!deferredPrompt) return;
    deferredPrompt.prompt();
    const { outcome } = await deferredPrompt.userChoice;
    if (outcome === "accepted") {
      setDeferredPrompt(null);
    }
  };

  const filteredProjects = projects.filter(p => {
    const q = search.toLowerCase();
    const matchesName = p.name?.toLowerCase().includes(q);
    const matchesMode = p.mode?.toLowerCase().includes(q);
    const matchesUrl = p.url?.toLowerCase().includes(q);
    const matchesLinks = Array.isArray(p.links) && p.links.some(l =>
      l.title?.toLowerCase().includes(q) || l.url?.toLowerCase().includes(q)
    );
    return matchesName || matchesMode || matchesUrl || matchesLinks;
  });

  return (
    <div style={{ minHeight: "100vh", background: "#f8fafc", fontFamily: "'DM Sans', sans-serif" }}>

      {/* Global Offline Mode Status Banner */}
      {!isOnline && (
        <div style={{
          background: "#1e293b",
          color: "#f8fafc",
          fontSize: 12,
          padding: "7px 16px",
          textAlign: "center",
          fontWeight: 600,
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          gap: 8,
          borderBottom: "1px solid #334155",
          position: "sticky",
          top: 0,
          zIndex: 2000
        }}>
          <span style={{ width: 8, height: 8, borderRadius: "50%", background: "#f59e0b", display: "inline-block" }} />
          Offline Mode — You are working offline. Cached project data is available.
        </div>
      )}

      {/* ── Projects list ── */}
      <div style={{ minHeight: "100vh", background: "#f1f5f9", color: "#0f172a" }}>
        <header style={{ background: "#ffffff", position: "sticky", top: 0, zIndex: 100, borderBottom: "1px solid #cbd5e1", boxShadow: "0 1px 3px rgba(15,23,42,0.04)" }}>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", padding: "0 36px", height: 58 }}>
            <div style={{ display: "flex", alignItems: "center", gap: 14 }}>
              <TresvanceLogo size={22} light={true} />
              <div style={{ width: 1, height: 20, background: "#cbd5e1" }} />
              <span style={{ fontSize: 10, textTransform: "uppercase", letterSpacing: 2, color: "#64748b", fontWeight: 600 }}>Softwares</span>
            </div>

            <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
              {deferredPrompt && !isStandalone && (
                <button onClick={handleInstallPwa}
                  style={{
                    background: "#f1f5f9", color: "#0f172a", border: "1px solid #cbd5e1",
                    padding: "7px 14px", borderRadius: 6, fontSize: 12, fontWeight: 700, cursor: "pointer", transition: "all .15s",
                    display: "flex", alignItems: "center", gap: 6
                  }}
                  onMouseEnter={e => e.currentTarget.style.background = "#e2e8f0"}
                  onMouseLeave={e => e.currentTarget.style.background = "#f1f5f9"}
                  title="Install Progressive Web App">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"></path>
                    <polyline points="7 10 12 15 17 10"></polyline>
                    <line x1="12" y1="15" x2="12" y2="3"></line>
                  </svg>
                  Install App
                </button>
              )}

              <a href="/admin/"
                style={{
                  background: "#1e293b", color: "#ffffff", border: "1px solid #1e293b",
                  padding: "8px 16px", borderRadius: 6, fontSize: 12, fontWeight: 700, cursor: "pointer", transition: "all .15s",
                  boxShadow: "0 1px 3px rgba(15,23,42,0.12)", textDecoration: "none", display: "inline-flex", alignItems: "center"
                }}
                onMouseEnter={e => e.currentTarget.style.background = "#0f172a"}
                onMouseLeave={e => e.currentTarget.style.background = "#1e293b"}>
                Admin Login
              </a>
            </div>
          </div>
        </header>

        <div style={{ maxWidth: 1100, margin: "0 auto", padding: "32px 24px 60px" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-end", marginBottom: 24 }}>
            <div>
              <h1 style={{ fontSize: 26, fontWeight: 700, color: "#0f172a", margin: 0 }}>Projects</h1>
              <p style={{ fontSize: 13, color: "#475569", marginTop: 4 }}>All active projects at Tresvance Softwares</p>
            </div>
            <input
              type="text" placeholder="Search projects..."
              value={search} onChange={(e) => setSearch(e.target.value)}
              style={{ border: "1px solid #cbd5e1", borderRadius: 7, padding: "9px 14px", fontSize: 13, width: 220, background: "#ffffff", color: "#0f172a", outline: "none", boxShadow: "0 1px 2px rgba(15,23,42,0.03)" }}
            />
          </div>

          {loading ? (
            <div style={emptyBox}>Loading projects...</div>
          ) : filteredProjects.length === 0 ? (
            <div style={emptyBox}>No projects found</div>
          ) : (
            <div style={{ background: "#ffffff", border: "1px solid #cbd5e1", borderRadius: 10, overflow: "hidden", boxShadow: "0 1px 4px rgba(15,23,42,0.05)" }}>
              <div style={{ display: "grid", gridTemplateColumns: "1.2fr 3.2fr 65px 1.6fr", background: "#f8fafc", borderBottom: "1px solid #cbd5e1" }}>
                {["Project Name", "Environments & Links", "Version", "Remarks"].map((h) => (
                  <div key={h} style={{ padding: "12px 18px", fontSize: 10, fontWeight: 700, textTransform: "uppercase", letterSpacing: 1.2, color: "#64748b" }}>{h}</div>
                ))}
              </div>

              {filteredProjects.map((project, i) => {
                const rawLinks = Array.isArray(project.links) && project.links.length > 0
                  ? project.links
                  : (project.url ? [{ title: "Live / Production", url: project.url, env: "prod", note: "" }] : []);

                return (
                  <div key={project.id}
                    style={{ display: "grid", gridTemplateColumns: "1.2fr 3.2fr 65px 1.6fr", borderBottom: "1px solid #e2e8f0", background: i % 2 === 0 ? "#ffffff" : "#f8fafc", transition: "background .15s" }}
                    onMouseEnter={e => e.currentTarget.style.background = "#f1f5f9"}
                    onMouseLeave={e => e.currentTarget.style.background = i % 2 === 0 ? "#ffffff" : "#f8fafc"}>

                    <div style={{ padding: "14px 18px", display: "flex", alignItems: "center", gap: 10 }}>
                      <div style={{ width: 8, height: 8, borderRadius: "50%", background: "#334155", flexShrink: 0 }} />
                      <span style={{ fontSize: 14, fontWeight: 600, color: "#0f172a" }}>{project.name}</span>
                    </div>

                    <div style={{ padding: "12px 18px", display: "flex", flexDirection: "column", justifyContent: "center", gap: 7, minWidth: 0 }}>
                      {rawLinks.length === 0 ? (
                        <span style={{ color: "#94a3b8", fontSize: 13 }}>—</span>
                      ) : (
                        rawLinks.map((link, lIdx) => {
                          const b = getEnvBadgeInfo(link.env, link.title);
                          const shortLabel = getShortLabel(link.title, link.env);
                          const linkNote = link.note || link.remarks;
                          return (
                            <div key={lIdx} style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0 }}>
                              {/* Environment Badge */}
                              <span style={{
                                display: "inline-flex",
                                alignItems: "center",
                                gap: 5,
                                background: b.bg,
                                border: `1px solid ${b.border}`,
                                color: b.text,
                                padding: "2px 7px",
                                borderRadius: 4,
                                fontSize: 10,
                                fontWeight: 700,
                                letterSpacing: 0.3,
                                flexShrink: 0,
                                minWidth: 44,
                                justifyContent: "center",
                                textTransform: "uppercase"
                              }}>
                                <span style={{ width: 5, height: 5, borderRadius: "50%", background: b.dot, flexShrink: 0 }} />
                                {shortLabel}
                              </span>

                              {/* Visible URL Link */}
                              <a
                                href={link.url}
                                target="_blank"
                                rel="noopener noreferrer"
                                title={link.url}
                                style={{
                                  fontSize: 12,
                                  color: "#0369a1",
                                  textDecoration: "none",
                                  overflow: "hidden",
                                  textOverflow: "ellipsis",
                                  whiteSpace: "nowrap",
                                  display: "inline-flex",
                                  alignItems: "center",
                                  gap: 4,
                                  fontWeight: 600,
                                  maxWidth: 240,
                                  minWidth: 0,
                                  flexShrink: 1
                                }}
                                onMouseEnter={e => {
                                  e.currentTarget.style.color = "#075985";
                                  e.currentTarget.style.textDecoration = "underline";
                                }}
                                onMouseLeave={e => {
                                  e.currentTarget.style.color = "#0369a1";
                                  e.currentTarget.style.textDecoration = "none";
                                }}>
                                <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                                  {link.url}
                                </span>
                                <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ opacity: 0.6, flexShrink: 0 }}>
                                  <path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"></path>
                                  <polyline points="15 3 21 3 21 9"></polyline>
                                  <line x1="10" y1="14" x2="21" y2="3"></line>
                                </svg>
                              </a>

                              {/* Note / Remarks for this link */}
                              {linkNote ? (
                                <span style={{
                                  fontSize: 11,
                                  color: "#475569",
                                  background: "#f1f5f9",
                                  border: "1px solid #cbd5e1",
                                  padding: "1px 8px",
                                  borderRadius: 4,
                                  whiteSpace: "nowrap",
                                  overflow: "hidden",
                                  textOverflow: "ellipsis",
                                  maxWidth: 240,
                                  flexShrink: 0,
                                  display: "inline-flex",
                                  alignItems: "center",
                                  gap: 4
                                }} title={linkNote}>
                                  <span>{linkNote}</span>
                                </span>
                              ) : null}
                            </div>
                          );
                        })
                      )}
                    </div>

                    <div style={{ padding: "14px 10px", display: "flex", alignItems: "center" }}>
                      <span style={{ fontSize: 11, color: "#475569", background: "#f1f5f9", border: "1px solid #cbd5e1", borderRadius: 4, padding: "2px 7px", fontWeight: 600 }}>v{project.version}</span>
                    </div>

                    <div style={{ padding: "14px 18px", display: "flex", alignItems: "flex-start" }}>
                      <span style={{ fontSize: 13, color: "#475569", lineHeight: 1.5, wordBreak: "break-word" }}>
                        {(() => {
                          const remText = project.remarks || "";
                          const cleanText = remText.replace(/\r?\n/g, " ");
                          if (cleanText.length > 50) {
                            return (
                              <span>
                                {cleanText.substring(0, 50)}...{" "}
                                <button onClick={() => setRemarksModalText(project.remarks)}
                                  style={{ background: "none", border: "none", color: "#0369a1", padding: 0, fontSize: 12, fontWeight: 700, cursor: "pointer", textDecoration: "underline" }}>
                                  Read More
                                </button>
                              </span>
                            );
                          }
                          return cleanText || <span style={{ color: "#94a3b8" }}>—</span>;
                        })()}
                      </span>
                    </div>
                  </div>
                );
              })}

              <div style={{ padding: "10px 18px", background: "#f8fafc", borderTop: "1px solid #cbd5e1", fontSize: 12, color: "#64748b" }}>
                {filteredProjects.length} project{filteredProjects.length !== 1 ? "s" : ""}
              </div>
            </div>
          )}
        </div>
      </div>

      {/* Remarks Modal Overlay */}
      {remarksModalText && (
        <div style={{
          position: "fixed", top: 0, left: 0, width: "100%", height: "100%",
          backgroundColor: "rgba(11, 18, 36, 0.75)", backdropFilter: "blur(6px)",
          display: "flex", alignItems: "center", justifyContent: "center", zIndex: 2000
        }}>
          <div style={{
            background: "#fff", borderRadius: 12, width: "100%", maxWidth: 500,
            padding: 24, boxShadow: "0 20px 25px -5px rgba(0,0,0,0.1)",
            border: "1px solid #e2e8f0", display: "flex", flexDirection: "column", gap: 16
          }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", borderBottom: "1px solid #f1f5f9", paddingBottom: 12 }}>
              <h3 style={{ fontSize: 16, fontWeight: 800, color: "#0f172a", margin: 0 }}>Project Remarks / Metadata</h3>
              <button onClick={() => setRemarksModalText(null)}
                style={{ background: "none", border: "none", fontSize: 18, color: "#94a3b8", cursor: "pointer", fontWeight: 700 }}>
                ×
              </button>
            </div>
            <div style={{ fontSize: 13, color: "#475569", lineHeight: 1.6, whiteSpace: "pre-line", maxHeight: 300, overflowY: "auto", padding: "4px 0" }}>
              {remarksModalText}
            </div>
            <div style={{ display: "flex", justifyContent: "flex-end", borderTop: "1px solid #f1f5f9", paddingTop: 12 }}>
              <button onClick={() => setRemarksModalText(null)}
                style={{ background: "#00a2e8", border: "none", borderRadius: 6, padding: "8px 16px", color: "#fff", fontSize: 12, fontWeight: 700, cursor: "pointer" }}>
                Close Details
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

// -- Styles --
const emptyBox = { background: "#fff", border: "1px solid #e2eaf0", borderRadius: 10, padding: 48, textAlign: "center", color: "#94a3b8", fontSize: 14 };
