import { useEffect, useState } from "react";
import axios from "axios";
import "./App.css";
import logoLight from "./assets/tresvance-logo-light.png";

// Public Projects page: every visible project with its environment links,
// version and remarks. Read-only; data comes from GET /api/home/.
// Dark theme, same palette as the admin (home/static/home/admin_theme.css).

const C = {
  page: "#0b0e14",
  surface: "#0d1117",
  surfaceAlt: "#10151c",
  surfaceHover: "#161b22",
  head: "#11161d",
  border: "#21262d",
  borderStrong: "#30363d",
  text: "#e6edf3",
  strong: "#f0f6fc",
  muted: "#8b949e",
  faint: "#6e7681",
  link: "#58a6ff",
  linkHover: "#79c0ff",
  accent: "#1ABCF8",
  button: "#1f6fb2",
  buttonHover: "#2a7fc6",
};

// -- Brand Logo (the logo printed on Tresvance quotations, light version) --
function TresvanceLogo({ size = 22 }) {
  return <img src={logoLight} alt="Tresvance" style={{ height: size, width: "auto", display: "block" }} />;
}

const getEnvBadgeInfo = (env = "", title = "") => {
  const e = (env || "").toLowerCase();
  const t = (title || "").toLowerCase();

  if (e === "prod" || t.includes("prod") || t.includes("live")) {
    return {
      bg: "rgba(45,212,191,0.10)",
      border: "rgba(45,212,191,0.35)",
      text: "#5eead4",
      dot: "#2dd4bf",
      icon: "",
      label: "Live / Production"
    };
  }
  if (e === "test" || t.includes("test") || t.includes("qa")) {
    return {
      bg: "rgba(251,191,36,0.10)",
      border: "rgba(251,191,36,0.35)",
      text: "#fcd34d",
      dot: "#f59e0b",
      icon: "",
      label: "Test Server"
    };
  }
  if (e === "dev" || t.includes("dev") || t.includes("local")) {
    return {
      bg: "rgba(56,189,248,0.10)",
      border: "rgba(56,189,248,0.35)",
      text: "#7dd3fc",
      dot: "#38bdf8",
      icon: "",
      label: "Development"
    };
  }
  if (e === "staging" || t.includes("staging")) {
    return {
      bg: "rgba(167,139,250,0.12)",
      border: "rgba(167,139,250,0.35)",
      text: "#c4b5fd",
      dot: "#a78bfa",
      icon: "",
      label: "Staging"
    };
  }
  return {
    bg: C.surfaceHover,
    border: C.borderStrong,
    text: C.muted,
    dot: C.faint,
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
  if (t.length > 9) return t.substring(0, 8) + "…";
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
    <div style={{ minHeight: "100vh", background: C.page, fontFamily: "'DM Sans', sans-serif" }}>

      {/* Global Offline Mode Status Banner */}
      {!isOnline && (
        <div style={{
          background: "#3b2a06",
          color: "#fcd34d",
          fontSize: 12,
          padding: "7px 16px",
          textAlign: "center",
          fontWeight: 600,
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          gap: 8,
          borderBottom: "1px solid #6b4e0f",
          position: "sticky",
          top: 0,
          zIndex: 2000
        }}>
          <span style={{ width: 8, height: 8, borderRadius: "50%", background: "#f59e0b", display: "inline-block" }} />
          Offline Mode — You are working offline. Cached project data is available.
        </div>
      )}

      {/* ── Projects list ── */}
      <div style={{ minHeight: "100vh", background: C.page, color: C.text }}>
        <header style={{ background: C.surface, position: "sticky", top: 0, zIndex: 100, borderBottom: `1px solid ${C.border}`, boxShadow: "0 1px 0 rgba(0,0,0,0.4)" }}>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", padding: "0 36px", height: 58 }}>
            <div style={{ display: "flex", alignItems: "center", gap: 14 }}>
              <TresvanceLogo size={22} />
              <div style={{ width: 1, height: 20, background: C.borderStrong }} />
              <span style={{ fontSize: 10, textTransform: "uppercase", letterSpacing: 2, color: C.muted, fontWeight: 600 }}>Softwares</span>
            </div>

            <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
              {deferredPrompt && !isStandalone && (
                <button onClick={handleInstallPwa}
                  style={{
                    background: C.surfaceHover, color: C.text, border: `1px solid ${C.borderStrong}`,
                    padding: "7px 14px", borderRadius: 6, fontSize: 12, fontWeight: 700, cursor: "pointer", transition: "all .15s",
                    display: "flex", alignItems: "center", gap: 6
                  }}
                  onMouseEnter={e => e.currentTarget.style.background = C.borderStrong}
                  onMouseLeave={e => e.currentTarget.style.background = C.surfaceHover}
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
                  background: C.button, color: "#ffffff", border: `1px solid ${C.button}`,
                  padding: "8px 16px", borderRadius: 6, fontSize: 12, fontWeight: 700, cursor: "pointer", transition: "all .15s",
                  boxShadow: "0 1px 3px rgba(0,0,0,0.3)", textDecoration: "none", display: "inline-flex", alignItems: "center"
                }}
                onMouseEnter={e => e.currentTarget.style.background = C.buttonHover}
                onMouseLeave={e => e.currentTarget.style.background = C.button}>
                Admin Login
              </a>
            </div>
          </div>
        </header>

        <div style={{ maxWidth: 1100, margin: "0 auto", padding: "32px 24px 60px" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-end", marginBottom: 24 }}>
            <div>
              <h1 style={{ fontSize: 26, fontWeight: 700, color: C.strong, margin: 0 }}>Projects</h1>
              <p style={{ fontSize: 13, color: C.muted, marginTop: 4 }}>All active projects at Tresvance Softwares</p>
            </div>
            <input
              type="text" placeholder="Search projects..."
              value={search} onChange={(e) => setSearch(e.target.value)}
              style={{ border: `1px solid ${C.borderStrong}`, borderRadius: 7, padding: "9px 14px", fontSize: 13, width: 220, background: C.surface, color: C.text, outline: "none" }}
            />
          </div>

          {loading ? (
            <div style={emptyBox}>Loading projects...</div>
          ) : filteredProjects.length === 0 ? (
            <div style={emptyBox}>No projects found</div>
          ) : (
            <div style={{ background: C.surface, border: `1px solid ${C.border}`, borderRadius: 10, overflow: "hidden", boxShadow: "0 1px 4px rgba(0,0,0,0.35)" }}>
              <div style={{ display: "grid", gridTemplateColumns: "1.2fr 3.2fr 65px 1.6fr", background: C.head, borderBottom: `1px solid ${C.border}` }}>
                {["Project Name", "Environments & Links", "Version", "Remarks"].map((h) => (
                  <div key={h} style={{ padding: "12px 18px", fontSize: 10, fontWeight: 700, textTransform: "uppercase", letterSpacing: 1.2, color: C.muted }}>{h}</div>
                ))}
              </div>

              {filteredProjects.map((project, i) => {
                const rawLinks = Array.isArray(project.links) && project.links.length > 0
                  ? project.links
                  : (project.url ? [{ title: "Live / Production", url: project.url, env: "prod", note: "" }] : []);

                return (
                  <div key={project.id}
                    style={{ display: "grid", gridTemplateColumns: "1.2fr 3.2fr 65px 1.6fr", borderBottom: `1px solid ${C.border}`, background: i % 2 === 0 ? C.surface : C.surfaceAlt, transition: "background .15s" }}
                    onMouseEnter={e => e.currentTarget.style.background = C.surfaceHover}
                    onMouseLeave={e => e.currentTarget.style.background = i % 2 === 0 ? C.surface : C.surfaceAlt}>

                    <div style={{ padding: "14px 18px", display: "flex", alignItems: "center", gap: 10 }}>
                      <div style={{ width: 8, height: 8, borderRadius: "50%", background: C.accent, flexShrink: 0 }} />
                      <span style={{ fontSize: 14, fontWeight: 600, color: C.strong }}>{project.name}</span>
                    </div>

                    <div style={{ padding: "12px 18px", display: "flex", flexDirection: "column", justifyContent: "center", gap: 7, minWidth: 0 }}>
                      {rawLinks.length === 0 ? (
                        <span style={{ color: C.faint, fontSize: 13 }}>—</span>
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
                                  color: C.link,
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
                                  e.currentTarget.style.color = C.linkHover;
                                  e.currentTarget.style.textDecoration = "underline";
                                }}
                                onMouseLeave={e => {
                                  e.currentTarget.style.color = C.link;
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
                                  color: C.muted,
                                  background: C.surfaceHover,
                                  border: `1px solid ${C.borderStrong}`,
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
                      <span style={{ fontSize: 11, color: C.muted, background: C.surfaceHover, border: `1px solid ${C.borderStrong}`, borderRadius: 4, padding: "2px 7px", fontWeight: 600 }}>{project.version ? `v${project.version}` : "—"}</span>
                    </div>

                    <div style={{ padding: "14px 18px", display: "flex", alignItems: "flex-start" }}>
                      <span style={{ fontSize: 13, color: C.muted, lineHeight: 1.5, wordBreak: "break-word" }}>
                        {(() => {
                          const remText = project.remarks || "";
                          const cleanText = remText.replace(/\r?\n/g, " ");
                          if (cleanText.length > 50) {
                            return (
                              <span>
                                {cleanText.substring(0, 50)}...{" "}
                                <button onClick={() => setRemarksModalText(project.remarks)}
                                  style={{ background: "none", border: "none", color: C.link, padding: 0, fontSize: 12, fontWeight: 700, cursor: "pointer", textDecoration: "underline" }}>
                                  Read More
                                </button>
                              </span>
                            );
                          }
                          return cleanText || <span style={{ color: C.faint }}>—</span>;
                        })()}
                      </span>
                    </div>
                  </div>
                );
              })}

              <div style={{ padding: "10px 18px", background: C.head, borderTop: `1px solid ${C.border}`, fontSize: 12, color: C.muted }}>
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
          backgroundColor: "rgba(1, 4, 9, 0.8)", backdropFilter: "blur(6px)",
          display: "flex", alignItems: "center", justifyContent: "center", zIndex: 2000
        }}>
          <div style={{
            background: C.surface, borderRadius: 12, width: "100%", maxWidth: 500,
            padding: 24, boxShadow: "0 20px 40px rgba(0,0,0,0.6)",
            border: `1px solid ${C.borderStrong}`, display: "flex", flexDirection: "column", gap: 16
          }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", borderBottom: `1px solid ${C.border}`, paddingBottom: 12 }}>
              <h3 style={{ fontSize: 16, fontWeight: 800, color: C.strong, margin: 0 }}>Project Remarks / Metadata</h3>
              <button onClick={() => setRemarksModalText(null)}
                style={{ background: "none", border: "none", fontSize: 18, color: C.muted, cursor: "pointer", fontWeight: 700 }}>
                ×
              </button>
            </div>
            <div style={{ fontSize: 13, color: C.text, lineHeight: 1.6, whiteSpace: "pre-line", maxHeight: 300, overflowY: "auto", padding: "4px 0" }}>
              {remarksModalText}
            </div>
            <div style={{ display: "flex", justifyContent: "flex-end", borderTop: `1px solid ${C.border}`, paddingTop: 12 }}>
              <button onClick={() => setRemarksModalText(null)}
                style={{ background: C.button, border: "none", borderRadius: 6, padding: "8px 16px", color: "#fff", fontSize: 12, fontWeight: 700, cursor: "pointer" }}>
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
const emptyBox = { background: C.surface, border: `1px solid ${C.border}`, borderRadius: 10, padding: 48, textAlign: "center", color: C.muted, fontSize: 14 };
