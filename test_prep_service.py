import os
import logging
from typing import List, Optional
from pydantic import BaseModel, Field
from google import genai
from google.genai import types

import docx
from docx.shared import Inches, Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH

import config

logger = logging.getLogger(__name__)


class SolvedTestQuestion(BaseModel):
    number: int = Field(description="Savol tartib raqami")
    question: str = Field(description="Test savoli matni")
    options: List[str] = Field(description="Variantlar ro'yxati (masalan: ['A) ...', 'B) ...', 'C) ...', 'D) ...'])")
    correct_option: str = Field(description="To'g'ri javob varianti (masalan: 'B) ...')")
    explanation: str = Field(description="Nima uchun aynan shu javob to'g'ri ekanligi haqida qisqa, tushunarli izoh (1-2 jumla)")


class TestPrepResult(BaseModel):
    title: str = Field(description="Test to'plami mavzusi yoki nomi")
    subject: str = Field(default="Umumiy fan", description="Fan nomi")
    questions: List[SolvedTestQuestion] = Field(description="Tahlil qilingan va yechilgan test savollari ro'yxati")


def _clean_json_str(raw: str) -> str:
    cleaned = raw.strip()
    if cleaned.startswith("```json"):
        cleaned = cleaned[7:]
    elif cleaned.startswith("```"):
        cleaned = cleaned[3:]
    if cleaned.endswith("```"):
        cleaned = cleaned[:-3]
    return cleaned.strip()


async def analyze_and_solve_test(
    raw_text: str,
    language: str = "uz",
    api_key: Optional[str] = None,
) -> TestPrepResult:
    """
    Talaba yuborgan test fayli matnidan savollarni ajratib oladi,
    har bir savolning to'g'ri javobini aniqlaydi va tayyorlanish uchun izohli test tuzadi.
    """
    key = api_key or config.GEMINI_API_KEY
    if not key:
        raise ValueError("GEMINI_API_KEY topilmadi!")

    client = genai.Client(api_key=key)
    candidate_models = [
        config.GEMINI_MODEL,
        "gemini-2.5-flash",
        "gemini-2.0-flash",
        "gemini-1.5-flash",
        "gemini-flash-latest",
    ]
    seen = set()
    models_to_try = [m for m in candidate_models if m and not (m in seen or seen.add(m))]

    system_instruction = (
        "Siz oliy ta'lim muassasasi professori va imtihon testlari bo'yicha ekspertsiz.\n"
        "Vazifangiz: Talaba yuborgan test fayli matnidagi barcha test savollarini aniqlash, "
        "har bir savol uchun eng aniq va to'g'ri javobni topish hamda talabaning imtihonga tayyorlanishi uchun "
        "qisqa, tushunarli ilmiy izoh (explanation) yozib berish.\n\n"
        "QAT'IY QOIDALAR:\n"
        "1. Fayldagi savollarni imkon qadar to'liq (maksimal 35-40 tagacha) ajratib oling.\n"
        "2. Agar savolda variantlar (A, B, C, D) berilgan bo'lsa, ularni saqlang; agar variantlar bo'lmasa, o'zingiz 4 ta mantiqiy variant (A, B, C, D) tuzing.\n"
        "3. 'correct_option' maydoniga to'g'ri javobni aniq yozing (masalan: 'B) Amir Temur').\n"
        "4. 'explanation' maydoniga nima uchun shu javob to'g'ri ekanligini 1-2 jumlada sodda va esda qolarli qilib tushuntiring.\n"
        "5. Barcha matnlar savodli va tushunarli bo'lsin. Javobni FAQAT TestPrepResult JSON formatida qaytaring."
    )

    prompt = f"""Quyidagi test fayli matnini tahlil qilib, to'g'ri javoblari va izohlari bilan tayyorlanish testini tuzib bering (til: {language}):

TEST MATNI:
\"\"\"
{raw_text[:15000]}
\"\"\""""

    last_err = None
    for model_name in models_to_try:
        try:
            logger.info(f"Test tahlil qilinmoqda ({model_name})...")
            response = await client.aio.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system_instruction,
                    response_mime_type="application/json",
                    response_schema=TestPrepResult,
                    temperature=0.3,
                ),
            )
            cleaned = _clean_json_str(response.text or "")
            return TestPrepResult.model_validate_json(cleaned)
        except Exception as e:
            logger.warning(f"analyze_and_solve_test {model_name} xatosi: {e}")
            last_err = e
            continue

    raise RuntimeError(f"Testni tahlil qilishda xatolik yuz berdi: {last_err}")


def create_test_prep_docx(result: TestPrepResult, output_path: Optional[str] = None) -> str:
    """Tayyorlanish uchun 2 qismli (1: Mashq savollari, 2: To'g'ri javoblar va izohlar) Word hujjati yaratadi."""
    doc = docx.Document()

    for sec in doc.sections:
        sec.top_margin = Inches(0.75)
        sec.bottom_margin = Inches(0.75)
        sec.left_margin = Inches(0.9)
        sec.right_margin = Inches(0.75)

    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(11.5)

    # Sarlavha
    title_p = doc.add_paragraph()
    title_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    t_run = title_p.add_run(f"IMTIHONGA TAYYORLANISH TESTI\n{result.title.upper()}")
    t_run.bold = True
    t_run.font.size = Pt(15)
    t_run.font.color.rgb = RGBColor(20, 60, 120)

    sub_p = doc.add_paragraph()
    sub_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    s_run = sub_p.add_run(f"Fan: {result.subject}  |  Jami savollar: {len(result.questions)} ta")
    s_run.italic = True
    s_run.font.size = Pt(10.5)
    s_run.font.color.rgb = RGBColor(90, 90, 90)

    # 1-BO'LIM: MASHQ UCHUN SAVOLLAR (JAVOBSIZ)
    h1 = doc.add_paragraph()
    h1.paragraph_format.space_before = Pt(12)
    h1_run = h1.add_run("1-BO'LIM. MUSTAQIL TAYYORLANISH UCHUN SAVOLLAR")
    h1_run.bold = True
    h1_run.font.size = Pt(13)
    h1_run.font.color.rgb = RGBColor(30, 80, 150)

    for q in result.questions:
        qp = doc.add_paragraph()
        qp.paragraph_format.space_before = Pt(8)
        qp.paragraph_format.space_after = Pt(2)
        q_run = qp.add_run(f"{q.number}. {q.question}")
        q_run.bold = True

        for opt in q.options:
            op = doc.add_paragraph()
            op.paragraph_format.left_indent = Inches(0.3)
            op.paragraph_format.space_before = Pt(1)
            op.paragraph_format.space_after = Pt(1)
            op.add_run(opt)

    doc.add_page_break()

    # 2-BO'LIM: TO'G'RI JAVOBLAR VA IZOHLAR
    h2 = doc.add_paragraph()
    h2.paragraph_format.space_before = Pt(6)
    h2_run = h2.add_run("2-BO'LIM. TO'G'RI JAVOBLAR KALITI VA IZOHLAR")
    h2_run.bold = True
    h2_run.font.size = Pt(13)
    h2_run.font.color.rgb = RGBColor(15, 110, 60)

    for q in result.questions:
        ans_p = doc.add_paragraph()
        ans_p.paragraph_format.space_before = Pt(6)
        ans_p.paragraph_format.space_after = Pt(1)
        r_num = ans_p.add_run(f"{q.number}. ")
        r_num.bold = True
        r_ans = ans_p.add_run(f"To'g'ri javob: {q.correct_option}")
        r_ans.bold = True
        r_ans.font.color.rgb = RGBColor(15, 120, 60)

        exp_p = doc.add_paragraph()
        exp_p.paragraph_format.left_indent = Inches(0.25)
        exp_p.paragraph_format.space_before = Pt(1)
        exp_p.paragraph_format.space_after = Pt(4)
        r_exp_lbl = exp_p.add_run("Izoh: ")
        r_exp_lbl.italic = True
        r_exp_lbl.bold = True
        exp_p.add_run(q.explanation)

    if not output_path:
        os.makedirs(config.OUTPUT_DIR, exist_ok=True)
        output_path = os.path.join(config.OUTPUT_DIR, "tayyorlanish_testi.docx")

    doc.save(output_path)
    return output_path
