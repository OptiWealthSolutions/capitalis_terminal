"""
Institutional Equity Research PDF Generator.
Combines Quantitative Metrics (LSE API / Capitalis Core) and Qualitative Due Diligence
(Moat, Management, Business Quality, Competitive Position, Governance) into an institutional ReportLab PDF.

Author: Léo Lombardini (Capitalis Software / Horacle Capital)
"""

from __future__ import annotations

import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image, KeepTogether, PageBreak, HRFlowable
)
from reportlab.pdfgen import canvas

import json
import sqlite3
from backend.decision_service import quant_context

DECISION_DB_PATH = Path("data/decision_v2.db")


def _fetch_stored_report(ticker: str) -> dict[str, Any] | None:
    # 1. Try MCP server if running
    try:
        import integrations.capitalis_mcp.server as mcp_srv
        data = mcp_srv.get_qualitative_report(ticker)
        if isinstance(data, dict) and not data.get("error") and data.get("report"):
            return data
    except Exception:
        pass

    # 2. Direct SQLite fallback
    if DECISION_DB_PATH.exists():
        with sqlite3.connect(DECISION_DB_PATH) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                """SELECT id, ticker, as_of, provider, model, composite, accepted, veto, assessment, payload, created_at
                   FROM qual_reports WHERE ticker = ? ORDER BY created_at DESC LIMIT 1""",
                (ticker,),
            ).fetchone()
            if row:
                return {
                    "id": row["id"],
                    "ticker": row["ticker"],
                    "as_of": row["as_of"],
                    "provider": row["provider"],
                    "model": row["model"],
                    "composite": row["composite"],
                    "accepted": bool(row["accepted"]),
                    "veto": bool(row["veto"]),
                    "assessment": json.loads(row["assessment"]) if row["assessment"] else {},
                    "report": json.loads(row["payload"]) if row["payload"] else {},
                    "created_at": row["created_at"],
                }
    return None


class InstitutionalNumberedCanvas(canvas.Canvas):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._saved_page_states: list[dict] = []

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        num_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self.draw_page_decorations(num_pages)
            super().showPage()
        super().save()

    def draw_page_decorations(self, page_count: int):
        self.saveState()
        self.setFont("Helvetica-Bold", 7.5)
        self.setFillColor(colors.HexColor("#475569"))

        # Header on pages > 1
        if self._pageNumber > 1:
            self.drawString(40, A4[1] - 28, "CAPITALIS SOFTWARE | NOTE DE RECHERCHE EQUITY & RISQUE QUANTITATIF")
            self.drawRightString(A4[0] - 40, A4[1] - 28, "SOURCES : LSE API & SEC EDGAR")
            self.setStrokeColor(colors.HexColor("#CBD5E1"))
            self.setLineWidth(0.5)
            self.line(40, A4[1] - 32, A4[0] - 40, A4[1] - 32)

        # Footer on all pages
        self.setStrokeColor(colors.HexColor("#CBD5E1"))
        self.setLineWidth(0.5)
        self.line(40, 34, A4[0] - 40, 34)

        self.setFont("Helvetica", 7.5)
        self.drawString(40, 24, "CONFIDENTIEL & USAGE INSTITUTIONNEL — CAPITALIS SOFTWARE V2 (CONÇU PAR LÉO LOMBARDINI)")
        page_str = f"Page {self._pageNumber} sur {page_count}"
        self.drawRightString(A4[0] - 40, 24, page_str)
        self.restoreState()


def _generate_radar_chart(pillars: dict[str, Any], output_path: str) -> None:
    categories = ["Moat", "Management", "Business Q.", "Comp. Position", "Governance"]
    keys = ["moat", "management", "business_quality", "competitive_position", "governance_risk"]

    scores = []
    for k in keys:
        p = pillars.get(k, {})
        scores.append(float(p.get("score") or 0.0))

    N = len(categories)
    angles = [n / float(N) * 2 * np.pi for n in range(N)]
    angles += angles[:1]
    scores += scores[:1]

    fig, ax = plt.subplots(figsize=(3.4, 2.7), subplot_kw=dict(polar=True), dpi=220)
    ax.set_theta_offset(np.pi / 2)
    ax.set_theta_direction(-1)

    plt.xticks(angles[:-1], categories, color="#1E293B", size=7, weight="bold")
    ax.set_rlabel_position(0)
    plt.yticks([1, 2, 3, 4, 5], ["1", "2", "3", "4", "5"], color="#94A3B8", size=6)
    plt.ylim(0, 5.6)
    ax.tick_params(pad=8)

    ax.plot(angles, scores, linewidth=1.8, linestyle="solid", color="#0284C7")
    ax.fill(angles, scores, color="#0284C7", alpha=0.25)
    ax.grid(color="#E2E8F0", linestyle="--", linewidth=0.5)

    plt.tight_layout()
    plt.savefig(output_path, transparent=False, facecolor="#FFFFFF", bbox_inches="tight")
    plt.close(fig)


def _generate_margins_chart(quant: dict[str, Any], output_path: str) -> None:
    metrics = ["Marge Brute", "Marge Op.", "Marge Nette", "ROE"]
    vals = [
        float(quant.get("grossMargins") or 0.0) * 100,
        float(quant.get("operatingMargins") or 0.0) * 100,
        float(quant.get("profitMargins") or 0.0) * 100,
        min(float(quant.get("returnOnEquity") or 0.0) * 100, 150.0), # cap for visual display
    ]

    fig, ax = plt.subplots(figsize=(3.4, 2.7), dpi=220)
    bar_colors = ["#0284C7", "#0EA5E9", "#38BDF8", "#059669"]
    bars = ax.bar(metrics, vals, color=bar_colors, width=0.52)

    ax.set_ylabel("Pourcentage (%)", fontsize=7.5, color="#475569", weight="bold")
    ax.tick_params(axis="x", labelsize=7.5, colors="#1E293B")
    ax.tick_params(axis="y", labelsize=7, colors="#64748B")
    ax.grid(axis="y", color="#F1F5F9", linestyle="--", linewidth=0.7)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color("#CBD5E1")
    ax.spines["bottom"].set_color("#CBD5E1")

    for bar in bars:
        h = bar.get_height()
        ax.annotate(f"{h:.1f}%",
                    xy=(bar.get_x() + bar.get_width() / 2, h),
                    xytext=(0, 2),
                    textcoords="offset points",
                    ha="center", va="bottom", fontsize=7, color="#0F172A", weight="bold")

    plt.tight_layout()
    plt.savefig(output_path, transparent=False, facecolor="#FFFFFF", bbox_inches="tight")
    plt.close(fig)


def generate_equity_research_pdf(ticker: str, output_path: str | None = None) -> str:
    ticker = ticker.strip().upper()
    
    # 1. Fetch Qualitative Report
    stored = _fetch_stored_report(ticker)
    if not stored:
        raise ValueError(f"No stored qualitative report found for {ticker}. Run research first.")
    
    report_data = stored.get("report") or {}
    assessment = stored.get("assessment") or {}
    
    # 2. Fetch Quantitative Data
    quant_name, quant = quant_context(ticker)

    if not output_path:
        reports_dir = Path("reports")
        reports_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_path = str(reports_dir / f"CAPITALIS_RESEARCH_{ticker}_{timestamp}.pdf")

    # Temp dir for charts
    with tempfile.TemporaryDirectory() as tmpdir:
        radar_img = os.path.join(tmpdir, "radar.png")
        margins_img = os.path.join(tmpdir, "margins.png")

        pillars = report_data.get("pillars", {})
        _generate_radar_chart(pillars, radar_img)
        _generate_margins_chart(quant, margins_img)

        # Build Document
        doc = SimpleDocTemplate(
            output_path,
            pagesize=A4,
            leftMargin=40,
            rightMargin=40,
            topMargin=42,
            bottomMargin=44,
        )

        printable_w = A4[0] - 80 # 515 pt
        styles = getSampleStyleSheet()

        title_style = ParagraphStyle(
            "DocTitle",
            parent=styles["Normal"],
            fontName="Helvetica-Bold",
            fontSize=15,
            leading=18,
            textColor=colors.HexColor("#0F172A"),
            spaceAfter=2,
        )

        sub_style = ParagraphStyle(
            "DocSub",
            parent=styles["Normal"],
            fontName="Helvetica-Oblique",
            fontSize=8.5,
            leading=11,
            textColor=colors.HexColor("#475569"),
            spaceAfter=8,
        )

        h1_style = ParagraphStyle(
            "Heading1_C",
            parent=styles["Normal"],
            fontName="Helvetica-Bold",
            fontSize=10,
            leading=13,
            textColor=colors.HexColor("#0F172A"),
            spaceBefore=7,
            spaceAfter=3,
            keepWithNext=True,
        )

        body_style = ParagraphStyle(
            "Body_C",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=8,
            leading=11,
            textColor=colors.HexColor("#1E293B"),
            alignment=4, # Justify
        )

        body_bold = ParagraphStyle(
            "Body_Bold",
            parent=body_style,
            fontName="Helvetica-Bold",
        )

        claim_style = ParagraphStyle(
            "Claim_C",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=7.2,
            leading=9.5,
            textColor=colors.HexColor("#334155"),
        )

        story: list[Any] = []

        # --- HEADER BANNER ---
        header_banner = [
            [
                Paragraph("<b>CAPITALIS TERMINAL V2</b> | QUANTITATIVE PORTFOLIO ENGINE", ParagraphStyle('H1', fontName='Helvetica-Bold', fontSize=8, textColor=colors.HexColor('#0284C7'))),
                Paragraph("HORACLE CAPITAL | INSTITUTIONAL SAAS", ParagraphStyle('H2', fontName='Helvetica-Bold', fontSize=8, alignment=2, textColor=colors.HexColor('#475569')))
            ]
        ]
        t_banner = Table(header_banner, colWidths=[printable_w * 0.6, printable_w * 0.4])
        t_banner.setStyle(TableStyle([
            ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
            ('BOTTOMPADDING', (0,0), (-1,-1), 1),
            ('TOPPADDING', (0,0), (-1,-1), 0),
        ]))
        story.append(t_banner)
        story.append(HRFlowable(width="100%", thickness=1, color=colors.HexColor("#0284C7"), spaceBefore=3, spaceAfter=6))

        # --- TITLE ---
        company_name = report_data.get("company_name") or quant.get("shortName") or ticker
        story.append(Paragraph(f"NOTE DE RECHERCHE INSTITUTIONNELLE : {company_name.upper()} ({ticker})", title_style))
        story.append(Paragraph("DUE DILIGENCE QUALITATIVE & DIAGNOSTIC DE VALORISATION FONDAMENTALE", sub_style))

        # --- METADATA TABLE ---
        composite = stored.get("composite") or assessment.get("composite") or 0.0
        veto_flag = assessment.get("veto", False)
        veto_text = "<font color='#DC2626'><b>VETO ACTIF (EXCLUSION)</b></font>" if veto_flag else "<font color='#16A34A'><b>CONFORME (ÉLIGIBLE HRP)</b></font>"

        meta_data = [
            [
                Paragraph("<b>Secteur :</b>", claim_style),
                Paragraph(str(quant.get("Sector", "N/A")), claim_style),
                Paragraph("<b>Industrie :</b>", claim_style),
                Paragraph(str(quant.get("Industry", "N/A")), claim_style),
                Paragraph("<b>Date Évaluation :</b>", claim_style),
                Paragraph(str(stored.get("as_of", datetime.now().strftime("%Y-%m-%d"))), claim_style),
            ],
            [
                Paragraph("<b>Score Composite :</b>", claim_style),
                Paragraph(f"<b>{composite:.3f} / 5.0</b>", claim_style),
                Paragraph("<b>Statut Filtre :</b>", claim_style),
                Paragraph(veto_text, claim_style),
                Paragraph("<b>Modèle IA :</b>", claim_style),
                Paragraph(f"{stored.get('provider', 'mcp')} ({stored.get('model', 'gemini')})", claim_style),
            ]
        ]
        t_meta = Table(meta_data, colWidths=[printable_w * 0.16, printable_w * 0.17, printable_w * 0.16, printable_w * 0.18, printable_w * 0.16, printable_w * 0.17])
        t_meta.setStyle(TableStyle([
            ('BACKGROUND', (0,0), (-1,-1), colors.HexColor('#F8FAFC')),
            ('BOX', (0,0), (-1,-1), 0.5, colors.HexColor('#E2E8F0')),
            ('INNERGRID', (0,0), (-1,-1), 0.5, colors.HexColor('#E2E8F0')),
            ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
            ('TOPPADDING', (0,0), (-1,-1), 3),
            ('BOTTOMPADDING', (0,0), (-1,-1), 3),
        ]))
        story.append(t_meta)
        story.append(Spacer(1, 6))

        # --- SECTION 1: THÈSE D'INVESTISSEMENT ---
        story.append(Paragraph("1. Thèse d'Investissement & Diagnostic Stratégique", h1_style))
        thesis_text = report_data.get("thesis") or "Aucune thèse enregistrée."
        story.append(Paragraph(thesis_text, body_style))
        story.append(Spacer(1, 5))

        # --- SECTION 2: KILL CRITERIA & CATALYSEURS ---
        kill_criteria = report_data.get("kill_criteria") or []
        catalysts = report_data.get("catalysts") or []

        kill_items = "".join([f"• <b>{kc}</b><br/>" for kc in kill_criteria])
        cat_items = "".join([f"• {c}<br/>" for c in catalysts])

        kc_cat_table = [
            [
                Paragraph("<b>Critères d'Invalidation Falsifiables (Kill Criteria)</b>", body_bold),
                Paragraph("<b>Catalyseurs Opérationnels à Moyen Terme</b>", body_bold),
            ],
            [
                Paragraph(kill_items or "Non renseigné", claim_style),
                Paragraph(cat_items or "Non renseigné", claim_style),
            ]
        ]
        t_kc = Table(kc_cat_table, colWidths=[printable_w * 0.52, printable_w * 0.48])
        t_kc.setStyle(TableStyle([
            ('BACKGROUND', (0,0), (0,0), colors.HexColor('#FEF2F2')),
            ('BACKGROUND', (1,0), (1,0), colors.HexColor('#F0FDF4')),
            ('BACKGROUND', (0,1), (0,1), colors.HexColor('#FFF5F5')),
            ('BACKGROUND', (1,1), (1,1), colors.HexColor('#F7FEE7')),
            ('BOX', (0,0), (-1,-1), 0.5, colors.HexColor('#CBD5E1')),
            ('INNERGRID', (0,0), (-1,-1), 0.5, colors.HexColor('#E2E8F0')),
            ('VALIGN', (0,0), (-1,-1), 'TOP'),
            ('TOPPADDING', (0,0), (-1,-1), 3),
            ('BOTTOMPADDING', (0,0), (-1,-1), 4),
        ]))
        story.append(t_kc)
        story.append(Spacer(1, 6))

        # --- VISUAL GRAPHS PANEL (RADAR + MARGINS) ---
        charts_table = [
            [
                Image(radar_img, width=printable_w * 0.49, height=130),
                Image(margins_img, width=printable_w * 0.49, height=130),
            ],
            [
                Paragraph("<i>Figure 1 : Évaluation des 5 Piliers Qualitatifs (Échelle 0-5)</i>", ParagraphStyle('F1', fontName='Helvetica-Oblique', fontSize=7, alignment=1, textColor=colors.HexColor('#475569'))),
                Paragraph("<i>Figure 2 : Structure des Marges & Rentabilité Opérationnelle (LSE API)</i>", ParagraphStyle('F2', fontName='Helvetica-Oblique', fontSize=7, alignment=1, textColor=colors.HexColor('#475569'))),
            ]
        ]
        t_charts = Table(charts_table, colWidths=[printable_w * 0.5, printable_w * 0.5])
        t_charts.setStyle(TableStyle([
            ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
            ('ALIGN', (0,0), (-1,-1), 'CENTER'),
            ('TOPPADDING', (0,0), (-1,-1), 0),
            ('BOTTOMPADDING', (0,0), (-1,-1), 2),
        ]))
        story.append(t_charts)
        story.append(Spacer(1, 4))

        # --- PAGE BREAK FOR STRUCTURED SECTION 3 & 4 ---
        story.append(PageBreak())

        # --- SECTION 3: PROFIL QUANTITATIF (LSE API & CAPITALIS) ---
        story.append(Paragraph("2. Métriques Quantitatives & Profil Financier (LSE API & Capitalis Core)", h1_style))

        def _fmt(val: Any, is_pct: bool = False, decimals: int = 2) -> str:
            if val is None or val == "":
                return "N/A"
            try:
                f = float(val)
                if is_pct:
                    return f"{f * 100:.{decimals}f}%"
                return f"{f:.{decimals}f}"
            except Exception:
                return str(val)

        mcap = quant.get("marketCap")
        mcap_str = f"{mcap / 1e9:.1f} Mrd $" if mcap and isinstance(mcap, (int, float)) else "N/A"

        quant_rows = [
            [
                Paragraph("<b>Capitalisation</b>", claim_style), Paragraph(mcap_str, claim_style),
                Paragraph("<b>P/E Trailing</b>", claim_style), Paragraph(_fmt(quant.get("trailingPE")), claim_style),
                Paragraph("<b>P/E Forward</b>", claim_style), Paragraph(_fmt(quant.get("forwardPE")), claim_style),
                Paragraph("<b>Price to Book</b>", claim_style), Paragraph(_fmt(quant.get("priceToBook")), claim_style),
            ],
            [
                Paragraph("<b>Marge Brute</b>", claim_style), Paragraph(_fmt(quant.get("grossMargins"), True), claim_style),
                Paragraph("<b>Marge Opér.</b>", claim_style), Paragraph(_fmt(quant.get("operatingMargins"), True), claim_style),
                Paragraph("<b>Marge Nette</b>", claim_style), Paragraph(_fmt(quant.get("profitMargins"), True), claim_style),
                Paragraph("<b>ROE</b>", claim_style), Paragraph(_fmt(quant.get("returnOnEquity"), True), claim_style),
            ],
            [
                Paragraph("<b>Croissance CA</b>", claim_style), Paragraph(_fmt(quant.get("revenueGrowth"), True), claim_style),
                Paragraph("<b>Dette / Equity</b>", claim_style), Paragraph(_fmt(quant.get("debtToEquity")), claim_style),
                Paragraph("<b>Piotroski F-Score</b>", claim_style), Paragraph(f"{_fmt(quant.get('F_Score'), decimals=0)} / 9", claim_style),
                Paragraph("<b>Score Global</b>", claim_style), Paragraph(f"{_fmt(quant.get('Total_Score'), decimals=3)}", claim_style),
            ]
        ]
        t_quant = Table(quant_rows, colWidths=[printable_w * 0.14, printable_w * 0.11] * 4)
        t_quant.setStyle(TableStyle([
            ('BACKGROUND', (0,0), (-1,-1), colors.HexColor('#FFFFFF')),
            ('ROWBACKGROUNDS', (0,0), (-1,-1), [colors.HexColor('#FFFFFF'), colors.HexColor('#F8FAFC')]),
            ('BOX', (0,0), (-1,-1), 0.5, colors.HexColor('#CBD5E1')),
            ('INNERGRID', (0,0), (-1,-1), 0.5, colors.HexColor('#E2E8F0')),
            ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
            ('TOPPADDING', (0,0), (-1,-1), 2.5),
            ('BOTTOMPADDING', (0,0), (-1,-1), 2.5),
        ]))
        story.append(t_quant)
        story.append(Spacer(1, 6))

        # --- SECTION 4: DUE DILIGENCE QUALITATIVE DES 5 PILIERS ---
        story.append(Paragraph("3. Diligence Qualitative des 5 Piliers Structurants", h1_style))

        pillar_labels = {
            "moat": "1. Avantage Compétitif Durable (Moat)",
            "management": "2. Qualité de la Direction & Allocation de Capital",
            "business_quality": "3. Qualité du Modèle Économique & Récurrence",
            "competitive_position": "4. Position Concurrentielle & Risque de Disruption",
            "governance_risk": "5. Gouvernance, Transparence & Risque Réglementaire",
        }

        pillar_table_content = [
            [
                Paragraph("<b>Pilier</b>", body_bold),
                Paragraph("<b>Score / Confiance</b>", body_bold),
                Paragraph("<b>Synthèse d'Analyse Qualitative & Preuves Documentées</b>", body_bold),
            ]
        ]

        for p_key, p_label in pillar_labels.items():
            p_obj = pillars.get(p_key, {})
            score_val = p_obj.get("score")
            conf_val = p_obj.get("confidence") or 0.0
            score_badge = f"<b>{score_val}/5</b> ({int(conf_val*100)}%)" if score_val is not None else "Unknown"
            
            p_summary = p_obj.get("summary") or "Non documenté."
            evidence_list = p_obj.get("evidence") or []
            
            ev_text = ""
            for ev in evidence_list:
                s_title = ev.get("source_title") or "Source primaire"
                claim = ev.get("claim", "")
                url = ev.get("source_url", "")
                pub = ev.get("published") or ""
                ev_text += f"<br/>• <i>{s_title} ({pub}) :</i> {claim} [<font color='#0284C7'><u>{url[:45]}...</u></font>]"

            desc_paragraph = Paragraph(f"{p_summary}{ev_text}", claim_style)

            pillar_table_content.append([
                Paragraph(f"<b>{p_label}</b>", claim_style),
                Paragraph(score_badge, claim_style),
                desc_paragraph,
            ])

        t_pillars = Table(pillar_table_content, colWidths=[printable_w * 0.28, printable_w * 0.16, printable_w * 0.56])
        t_pillars.setStyle(TableStyle([
            ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#F1F5F9')),
            ('ROWBACKGROUNDS', (0,1), (-1,-1), [colors.HexColor('#FFFFFF'), colors.HexColor('#F8FAFC')]),
            ('BOX', (0,0), (-1,-1), 0.5, colors.HexColor('#CBD5E1')),
            ('INNERGRID', (0,0), (-1,-1), 0.5, colors.HexColor('#E2E8F0')),
            ('VALIGN', (0,0), (-1,-1), 'TOP'),
            ('TOPPADDING', (0,0), (-1,-1), 3),
            ('BOTTOMPADDING', (0,0), (-1,-1), 3.5),
        ]))
        story.append(t_pillars)
        story.append(Spacer(1, 6))

        # --- SECTION 5: RED FLAGS & GESTION DES RISQUES ---
        story.append(Paragraph("4. Matrice des Risques & Drapeaux Rouges (Red Flags)", h1_style))
        red_flags = report_data.get("red_flags") or []

        if red_flags:
            rf_table = [
                [
                    Paragraph("<b>Sévérité</b>", body_bold),
                    Paragraph("<b>Catégorie</b>", body_bold),
                    Paragraph("<b>Fait Documenté & Preuve Associée</b>", body_bold),
                ]
            ]
            for rf in red_flags:
                sev = rf.get("severity", "medium").upper()
                sev_color = "#DC2626" if sev == "HIGH" else ("#D97706" if sev == "MEDIUM" else "#2563EB")
                sev_badge = f"<font color='{sev_color}'><b>{sev}</b></font>"
                cat = rf.get("category", "other").replace("_", " ").title()
                
                ev = rf.get("evidence", {})
                claim = ev.get("claim", "")
                src = ev.get("source_title", "Source")
                
                rf_table.append([
                    Paragraph(sev_badge, claim_style),
                    Paragraph(cat, claim_style),
                    Paragraph(f"{claim} <i>({src})</i>", claim_style),
                ])
            
            t_rf = Table(rf_table, colWidths=[printable_w * 0.14, printable_w * 0.22, printable_w * 0.64])
            t_rf.setStyle(TableStyle([
                ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#FEF2F2')),
                ('BOX', (0,0), (-1,-1), 0.5, colors.HexColor('#CBD5E1')),
                ('INNERGRID', (0,0), (-1,-1), 0.5, colors.HexColor('#E2E8F0')),
                ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
                ('TOPPADDING', (0,0), (-1,-1), 2.5),
                ('BOTTOMPADDING', (0,0), (-1,-1), 2.5),
            ]))
            story.append(t_rf)
        else:
            story.append(Paragraph("Aucun red flag identifié pour cette entreprise.", body_style))

        story.append(Spacer(1, 8))

        # --- CADRE DE FERMETURE MÉTHODOLOGIQUE ---
        disclaimer_text = (
            "<b>CADRE MÉTHODOLOGIQUE DE DILIGENCE CAPITALIS :</b> Le score qualitatif n'est jamais utilisé pour "
            "simuler des rendements passés dans les backtests afin d'éliminer rigoureusement tout biais de regard vers l'avant "
            "(look-ahead bias) intrinsèque aux modèles LLM. Ce rapport est utilisé exclusivement comme filtre d'exclusion (veto) "
            "et pour borner l'inclinaison des pondérations de portefeuilles HRP (kappa <= 0.5). "
            "Capitalis Software V2 est développé par Léo Lombardini, filiale de Horacle Capital."
        )
        t_disc = Table([[Paragraph(disclaimer_text, ParagraphStyle('Disc', fontName='Helvetica-Oblique', fontSize=6.5, leading=8.5, textColor=colors.HexColor('#64748B')))]], colWidths=[printable_w])
        t_disc.setStyle(TableStyle([
            ('BACKGROUND', (0,0), (-1,-1), colors.HexColor('#F8FAFC')),
            ('BOX', (0,0), (-1,-1), 0.5, colors.HexColor('#E2E8F0')),
            ('TOPPADDING', (0,0), (-1,-1), 4),
            ('BOTTOMPADDING', (0,0), (-1,-1), 4),
        ]))
        story.append(t_disc)

        # Build PDF
        doc.build(story, canvasmaker=InstitutionalNumberedCanvas)

    return str(Path(output_path).resolve())
