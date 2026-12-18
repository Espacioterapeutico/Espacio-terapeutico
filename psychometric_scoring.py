# -*- coding: utf-8 -*-
"""
psychometric_scoring.py
Motor psicométrico y baremos de corrección oficial para evaluaciones psicológicas en Espacio Terapéutico:
- ASRS v1.1 OMS (Adult ADHD Self-Report Scale - TDAH Adultos)
- BDI-II (Inventario de Depresión de Beck - Segunda Edición)
- BAI (Inventario de Ansiedad de Beck)
- AQ (Cociente de Espectro Autista - Baron-Cohen)
- CAT-Q (Cuestionario de Camuflaje de Rasgos Autistas - Hull et al.)
- TCS (Escala de Congruencia Transgénero)
- UGDS-GS (Escala de Disforia de Género de Utrecht)
- RAADS-R (Escala Revisada para Diagnóstico de Autismo y Asperger)
- HOLLAND (Test de Intereses Vocacionales RIASEC)
"""

import json

def _extract_answer_map(answers):
    """Extrae un mapa {item_num: valor_int} seguro a partir de cualquier estructura de respuestas."""
    ans_map = {}
    if not isinstance(answers, dict):
        return ans_map
    for k, v in answers.items():
        try:
            num_digits = ''.join(c for c in str(k) if c.isdigit())
            if not num_digits:
                continue
            num = int(num_digits)
            # Manejar valor
            if isinstance(v, (int, float)):
                ans_map[num] = int(v)
            elif str(v).strip().replace('.', '', 1).isdigit():
                ans_map[num] = int(float(str(v).strip()))
        except (ValueError, TypeError):
            continue
    return ans_map


# =========================================================================
# 1. ASRS v1.1 OMS (TDAH EN EL ADULTO)
# =========================================================================
def process_asrs_adhd_scoring(answers):
    """
    ASRS v1.1 OMS (Adult ADHD Self-Report Scale)
    18 ítems con escala Likert de 5 opciones (0=Nunca, 1=Raramente, 2=Algunas veces, 3=A menudo, 4=Muy a menudo).
    
    Estructura Oficial OMS / DSM-5:
    - Parte A (Screener OMS de 6 preguntas, ítems 1-6):
        * Ítems 1, 2, 3: respuesta >= 2 (Algunas veces) = 1 punto screener.
        * Ítems 4, 5, 6: respuesta >= 3 (A menudo) = 1 punto screener.
        * Umbral Clínico OMS: Puntaje >= 4/6 indica ALTA PROBABILIDAD DE TDAH.
    - Subescala Desatención (Ítems 1 al 9, 0 a 36 pts).
    - Subescala Hiperactividad / Impulsividad (Ítems 10 al 18, 0 a 36 pts).
    - Puntuación Total Directa: 0 a 72 pts.
    """
    ans_map = _extract_answer_map(answers)
    
    inattention_items = [1, 2, 3, 4, 5, 6, 7, 8, 9]
    hyper_items = [10, 11, 12, 13, 14, 15, 16, 17, 18]
    
    inattention_score = sum(ans_map.get(i, 0) for i in inattention_items)
    hyper_score = sum(ans_map.get(i, 0) for i in hyper_items)
    total_score = inattention_score + hyper_score
    
    # Screener OMS (ítems 1 al 6)
    screener_score = 0
    for num in [1, 2, 3]:
        if ans_map.get(num, 0) >= 2:
            screener_score += 1
    for num in [4, 5, 6]:
        if ans_map.get(num, 0) >= 3:
            screener_score += 1

    screener_pos = screener_score >= 4
    
    # Niveles dimensionales
    def get_dim_level(score):
        if score >= 24:
            return "Elevado (Clínicamente Significativo)", "severo"
        elif score >= 17:
            return "Moderado (Sintomatología Probable)", "moderado"
        elif score >= 12:
            return "Leve / Subclínico", "leve"
        else:
            return "Normal / No Significativo", "normal"
            
    inat_desc, inat_alerta = get_dim_level(inattention_score)
    hyper_desc, hyper_alerta = get_dim_level(hyper_score)
    
    # Clasificación diagnóstica (DSM-5 / OMS)
    if inattention_score >= 24 and hyper_score >= 24:
        classification = "TDAH - Presentación Combinada (Inatención e Hiperactividad)"
        subtipo = "Presentación Combinada (TDAH-C) - Alta Severidad"
        alerta_global = "severo"
    elif inattention_score >= 24:
        classification = "TDAH - Presentación Predominantemente Inatenta (TDAH-I)"
        subtipo = "Presentación Predominantemente Inatenta"
        alerta_global = "severo"
    elif hyper_score >= 24:
        classification = "TDAH - Presentación Predominantemente Hiperactiva/Impulsiva (TDAH-HI)"
        subtipo = "Presentación Predominantemente Hiperactiva/Impulsiva"
        alerta_global = "severo"
    elif screener_pos or total_score >= 32:
        classification = "Sintomatología Sugestiva de TDAH (Cribado OMS Positivo)"
        subtipo = "Sintomatología Subclínica o en Rango Límite"
        alerta_global = "moderado"
    else:
        classification = "Sin indicadores significativos de TDAH (Dentro de límites normales)"
        subtipo = "Dentro de Límites Normales"
        alerta_global = "normal"
        
    subscales_dict = {
        "Cribado Rápido OMS (Parte A - Ítems 1-6)": {
            "pd": f"{screener_score} / 6",
            "baremo": "Punto de corte clínico >= 4",
            "nivel": "Positivo para TDAH" if screener_pos else "Negativo",
            "criterio": "Alta probabilidad de TDAH en el adulto según baremo OMS" if screener_pos else "Baja probabilidad según cribado inicial",
            "alerta": "severo" if screener_pos else "normal"
        },
        "Desatención (Ítems 1 al 9)": {
            "pd": f"{inattention_score} / 36",
            "baremo": "Corte >= 24 Elevado (17-23 Moderado, 0-16 Normal)",
            "nivel": inat_desc,
            "criterio": "Déficit atencional y de organización clínicamente relevante" if inattention_score >= 17 else "Dentro del rango esperado",
            "alerta": inat_alerta
        },
        "Hiperactividad e Impulsividad (Ítems 10 al 18)": {
            "pd": f"{hyper_score} / 36",
            "baremo": "Corte >= 24 Elevado (17-23 Moderado, 0-16 Normal)",
            "nivel": hyper_desc,
            "criterio": "Inquietud psicomotora, impulsividad y verborrea relevante" if hyper_score >= 17 else "Dentro del rango esperado",
            "alerta": hyper_alerta
        },
        "Puntuación Total ASRS (18 Ítems)": {
            "pd": f"{total_score} / 72",
            "baremo": "Corte sugerido: >= 40 muy alto, 24-39 moderado",
            "nivel": "Elevado" if total_score >= 40 else ("Moderado" if total_score >= 24 else "Normal"),
            "criterio": classification,
            "alerta": alerta_global
        }
    }
    
    screener_txt = "POSITIVO (cumple 4 o más criterios sombreados de la OMS)" if screener_pos else "NEGATIVO (no alcanza el umbral de cribado OMS)"
    interpretation = (
        f"INFORME PSICOMÉTRICO ASRS v1.1 OMS (TDAH EN EL ADULTO):\n"
        f"• Clasificación Clínica según Baremo: {classification}\n"
        f"• Subtipo según Criterios DSM-5: {subtipo}\n"
        f"• Cribado OMS (Ítems 1 al 6): {screener_score}/6 puntos — {screener_txt}.\n"
        f"• Desatención (Ítems 1-9): {inattention_score}/36 pts ({inat_desc}).\n"
        f"• Hiperactividad e Impulsividad (Ítems 10-18): {hyper_score}/36 pts ({hyper_desc}).\n"
        f"• Puntuación Total Directa: {total_score}/72 pts.\n\n"
        f"Juicio Clínico: "
        + (f"El perfil obtenido presenta sintomatología congruente con un Trastorno por Déficit de Atención e Hiperactividad en el adulto. Los puntajes reflejan dificultades significativas en autorregulación ejecutiva, atención focalizada y/o control de impulsos. Se sugiere correlacionar con historia retrospectiva en la infancia y evaluación neuropsicológica complementaria." if screener_pos or total_score >= 28 else "Las puntuaciones obtenidas no alcanzan significación clínica para sospecha de TDAH. Las funciones de atención y control de impulsos se sitúan dentro de la norma poblacional.")
    )
    
    return float(total_score), subscales_dict, classification, interpretation


# =========================================================================
# 1.1 ASRS v1.1 INFORMANTES / FAMILIARES (TDAH EN EL ADULTO)
# =========================================================================
def process_asrs_inf_scoring(answers):
    """
    ASRS v1.1 OMS — Versión Informantes / Familiares (Adult ADHD Rating Scale)
    18 ítems evaluados por un familiar, pareja o conviviente sobre el adulto.
    Escala Likert: 0=Nunca, 1=Raramente, 2=Algunas veces, 3=A menudo, 4=Muy a menudo.
    - Parte A (Cribado OMS 6 ítems):
        * Ítems 1, 2, 3: >= 2 (Algunas veces) = 1 punto positivo
        * Ítems 4, 5, 6: >= 3 (A menudo) = 1 punto positivo
        * Umbral Clínico: >= 4/6 indica alta probabilidad observable de TDAH
    - Desatención: Ítems 1 al 9 (0 a 36 pts)
    - Hiperactividad / Impulsividad: Ítems 10 al 18 (0 a 36 pts)
    - Total: 0 a 72 pts
    """
    ans_map = _extract_answer_map(answers)
    inattention_items = [1, 2, 3, 4, 5, 6, 7, 8, 9]
    hyper_items = [10, 11, 12, 13, 14, 15, 16, 17, 18]
    
    inattention_score = sum(ans_map.get(i, 0) for i in inattention_items)
    hyper_score = sum(ans_map.get(i, 0) for i in hyper_items)
    total_score = inattention_score + hyper_score
    
    screener_score = 0
    for num in [1, 2, 3]:
        if ans_map.get(num, 0) >= 2:
            screener_score += 1
    for num in [4, 5, 6]:
        if ans_map.get(num, 0) >= 3:
            screener_score += 1

    screener_pos = screener_score >= 4
    
    def get_dim_level(score):
        if score >= 24:
            return "Elevado (Clínicamente Significativo)", "severo"
        elif score >= 17:
            return "Moderado (Sintomatología Probable)", "moderado"
        elif score >= 12:
            return "Leve / Subclínico", "leve"
        else:
            return "Normal / No Significativo", "normal"
            
    inat_desc, inat_alerta = get_dim_level(inattention_score)
    hyper_desc, hyper_alerta = get_dim_level(hyper_score)
    
    if inattention_score >= 24 and hyper_score >= 24:
        classification = "TDAH Reportado por Familiar - Presentación Combinada (TDAH-C)"
        subtipo = "Presentación Combinada (Desatención e Hiperactividad/Impulsividad)"
        alerta_global = "severo"
    elif inattention_score >= 24:
        classification = "TDAH Reportado por Familiar - Predominio Inatento (TDAH-I)"
        subtipo = "Presentación Predominantemente Inatenta"
        alerta_global = "severo"
    elif hyper_score >= 24:
        classification = "TDAH Reportado por Familiar - Predominio Hiperactivo/Impulsivo (TDAH-HI)"
        subtipo = "Presentación Predominantemente Hiperactiva/Impulsiva"
        alerta_global = "severo"
    elif screener_pos or total_score >= 32:
        classification = "Sintomatología Observable Sugestiva de TDAH (Cribado Familiar Positivo)"
        subtipo = "Sintomatología Subclínica o en Rango Límite según Informante"
        alerta_global = "moderado"
    else:
        classification = "Sin indicadores significativos de TDAH según Informante"
        subtipo = "Dentro de Límites Normales según Informante"
        alerta_global = "normal"
        
    subscales_dict = {
        "Cribado Rápido OMS (Parte A - Ítems 1-6)": {
            "pd": f"{screener_score} / 6",
            "baremo": "Punto de corte clínico >= 4",
            "nivel": "Positivo para TDAH" if screener_pos else "Negativo",
            "criterio": "Alta sospecha observable de TDAH según reporte del familiar" if screener_pos else "Baja probabilidad según cribado inicial",
            "alerta": "severo" if screener_pos else "normal"
        },
        "Desatención Observable (Ítems 1 al 9)": {
            "pd": f"{inattention_score} / 36",
            "baremo": "Corte >= 24 Elevado (17-23 Moderado, 0-16 Normal)",
            "nivel": inat_desc,
            "criterio": "Dificultades notorias en atención y organización en el entorno cotidiano" if inattention_score >= 17 else "Dentro del rango esperado",
            "alerta": inat_alerta
        },
        "Hiperactividad e Impulsividad Observable (Ítems 10 al 18)": {
            "pd": f"{hyper_score} / 36",
            "baremo": "Corte >= 24 Elevado (17-23 Moderado, 0-16 Normal)",
            "nivel": hyper_desc,
            "criterio": "Inquietud motora, impaciencia y conductas impulsivas observadas" if hyper_score >= 17 else "Dentro del rango esperado",
            "alerta": hyper_alerta
        },
        "Puntuación Total ASRS Informante": {
            "pd": f"{total_score} / 72",
            "baremo": "Corte sugerido: >= 40 muy alto, 24-39 moderado",
            "nivel": "Elevado" if total_score >= 40 else ("Moderado" if total_score >= 24 else "Normal"),
            "criterio": classification,
            "alerta": alerta_global
        }
    }
    
    screener_txt = "POSITIVO (cumple 4 o más criterios sombreados de la OMS)" if screener_pos else "NEGATIVO (no alcanza el umbral de cribado OMS)"
    interpretation = (
        f"INFORME PSICOMÉTRICO ASRS v1.1 OMS — REPORTE DE INFORMANTES (TDAH EN EL ADULTO):\n"
        f"• Clasificación Clínica según Informante: {classification}\n"
        f"• Subtipo según Criterios DSM-5: {subtipo}\n"
        f"• Cribado OMS (Ítems 1 al 6): {screener_score}/6 puntos — {screener_txt}.\n"
        f"• Desatención (Ítems 1-9): {inattention_score}/36 pts ({inat_desc}).\n"
        f"• Hiperactividad e Impulsividad (Ítems 10-18): {hyper_score}/36 pts ({hyper_desc}).\n"
        f"• Puntuación Total Directa: {total_score}/72 pts.\n\n"
        f"Juicio Clínico: "
        + (f"El familiar o conviviente reporta una frecuencia sustancial de manifestaciones clínicas compatibles con TDAH en la vida cotidiana del adulto. Se recomienda contrastar directamente ítem por ítem con el auto-reporte del consultante para identificar áreas de concordancia y posibles sesgos de subestimación." if screener_pos or total_score >= 28 else "El reporte del informante no evidencia manifestaciones atencionales ni hiperactivas/impulsivas que superen el umbral clínico esperado.")
    )
    return float(total_score), subscales_dict, classification, interpretation


# =========================================================================
# 1.2 BAARS-IV INFORMANTES (ESCALA DE BARKLEY DE TDAH EN ADULTOS)
# =========================================================================
def process_baars_inf_scoring(answers):
    """
    BAARS-IV (Barkley Adult ADHD Rating Scale - IV: Informant Report - Russell A. Barkley)
    18 ítems directos DSM-5 de funcionamiento actual en adultos calificados por un familiar/pareja.
    Escala: 1=Nunca o rara vez, 2=A veces, 3=A menudo, 4=Muy a menudo.
    Puntuación Directa: 18 a 72 puntos.
    Recuento de síntomas presentes de Barkley/DSM-5:
      - Respuesta 3 o 4 (A menudo o Muy a menudo) = Síntoma Presente (1 punto síntoma).
      - Desatención: ítems 1 a 9 (Criterio DSM-5 adulto: >= 5 síntomas).
      - Hiperactividad: ítems 10 a 14 (5 ítems).
      - Impulsividad: ítems 15 a 18 (4 ítems).
      - Hiperactividad/Impulsividad Total: ítems 10 a 18 (Criterio DSM-5 adulto: >= 5 síntomas).
    """
    ans_map = _extract_answer_map(answers)
    
    inat_items = list(range(1, 10))
    hyper_items = list(range(10, 15))
    impuls_items = list(range(15, 19))
    hi_items = list(range(10, 19))
    
    # Puntuaciones directas (sumas 1-4)
    inat_pd = sum(ans_map.get(i, 1) for i in inat_items)
    hyper_pd = sum(ans_map.get(i, 1) for i in hyper_items)
    impuls_pd = sum(ans_map.get(i, 1) for i in impuls_items)
    hi_pd = hyper_pd + impuls_pd
    total_pd = inat_pd + hi_pd
    
    # Recuento de síntomas (>= 3)
    inat_symptoms = sum(1 for i in inat_items if ans_map.get(i, 1) >= 3)
    hyper_symptoms = sum(1 for i in hyper_items if ans_map.get(i, 1) >= 3)
    impuls_symptoms = sum(1 for i in impuls_items if ans_map.get(i, 1) >= 3)
    hi_symptoms = hyper_symptoms + impuls_symptoms
    total_symptoms = inat_symptoms + hi_symptoms
    
    criterio_inat = inat_symptoms >= 5
    criterio_hi = hi_symptoms >= 5
    
    if criterio_inat and criterio_hi:
        classification = "TDAH en Adultos - Presentación Combinada (Criterio DSM-5 / Barkley Superado)"
        alerta = "severo"
        diag_crit = "Cumple criterios diagnósticos en ambos dominios (>= 5 síntomas en cada uno)"
    elif criterio_inat:
        classification = "TDAH en Adultos - Presentación Predominantemente Inatenta (Criterio DSM-5)"
        alerta = "severo"
        diag_crit = "Cumple criterios diagnósticos en Desatención (>= 5 síntomas presentes)"
    elif criterio_hi:
        classification = "TDAH en Adultos - Presentación Hiperactiva/Impulsiva (Criterio DSM-5)"
        alerta = "severo"
        diag_crit = "Cumple criterios diagnósticos en Hiperactividad/Impulsividad (>= 5 síntomas)"
    elif total_symptoms >= 4 or total_pd >= 36:
        classification = "Sintomatología Significativa de TDAH (Rango Subumbral / Zona Límite)"
        alerta = "moderado"
        diag_crit = "Presencia de rasgos clínicos notorios sin alcanzar el umbral completo de 5 síntomas"
    else:
        classification = "Dentro de Límites Normales para Adultos (Sin sospecha clínica)"
        alerta = "normal"
        diag_crit = "Sintomatología dentro del promedio poblacional"
        
    subscales_dict = {
        "Desatención (Ítems 1-9)": {
            "pd": f"{inat_pd} pts ({inat_symptoms}/9 síntomas)",
            "baremo": "Corte DSM-5: >= 5 síntomas (>= 27 pts)",
            "nivel": "Clínico (Cumple criterio)" if criterio_inat else ("Limítrofe" if inat_symptoms >= 3 else "Normal"),
            "criterio": "Fallas frecuentes en atención sostenida, organización y memoria de trabajo" if criterio_inat else "Parámetros habituales",
            "alerta": "severo" if criterio_inat else ("moderado" if inat_symptoms >= 3 else "normal")
        },
        "Hiperactividad Motora (Ítems 10-14)": {
            "pd": f"{hyper_pd} pts ({hyper_symptoms}/5 síntomas)",
            "baremo": "Media adulta: ~7-9 pts",
            "nivel": "Elevado" if hyper_symptoms >= 3 else "Normal",
            "criterio": "Inquietud motriz constante reportada por informante",
            "alerta": "severo" if hyper_symptoms >= 3 else "normal"
        },
        "Impulsividad (Ítems 15-18)": {
            "pd": f"{impuls_pd} pts ({impuls_symptoms}/4 síntomas)",
            "baremo": "Media adulta: ~6-8 pts",
            "nivel": "Elevado" if impuls_symptoms >= 3 else "Normal",
            "criterio": "Interrupción de turnos y respuestas precipitadas",
            "alerta": "severo" if impuls_symptoms >= 3 else "normal"
        },
        "Hiperactividad e Impulsividad Total (Ítems 10-18)": {
            "pd": f"{hi_pd} pts ({hi_symptoms}/9 síntomas)",
            "baremo": "Corte DSM-5: >= 5 síntomas (>= 27 pts)",
            "nivel": "Clínico (Cumple criterio)" if criterio_hi else ("Limítrofe" if hi_symptoms >= 3 else "Normal"),
            "criterio": "Inquietud, impaciencia y pobre autorregulación conductual" if criterio_hi else "Parámetros habituales",
            "alerta": "severo" if criterio_hi else ("moderado" if hi_symptoms >= 3 else "normal")
        },
        "Total Síntomas Clínicos BAARS-IV (Barkley)": {
            "pd": f"{total_pd} pts ({total_symptoms}/18 síntomas)",
            "baremo": "Corte Global: >= 5 síntomas en algún dominio",
            "nivel": classification,
            "criterio": diag_crit,
            "alerta": alerta
        }
    }
    
    interpretation = (
        f"INFORME DE EVALUACIÓN BAARS-IV — ESCALA DE BARKLEY PARA INFORMANTES (TDAH EN EL ADULTO):\n"
        f"• Puntuación Directa Total: {total_pd} / 72 puntos.\n"
        f"• Recuento Total de Síntomas Presentes (frecuencia 'A menudo' o 'Muy a menudo'): {total_symptoms} / 18 síntomas.\n"
        f"• Diagnóstico Dimensional según Informante: {classification}.\n"
        f"• Criterio DSM-5 de Desatención: {inat_symptoms}/9 síntomas presentes ({'CUMPLE UMBRAL' if criterio_inat else 'No cumple umbral'}).\n"
        f"• Criterio DSM-5 de Hiperactividad/Impulsividad: {hi_symptoms}/9 síntomas presentes ({'CUMPLE UMBRAL' if criterio_hi else 'No cumple umbral'}).\n\n"
        f"Juicio Clínico según Baremo de Barkley: "
        + (f"El reporte del informante (familiar o pareja) confirma la presencia de disfunción ejecutiva y síntomas de TDAH clínicamente significativos en la vida adulta, superando el umbral de corte de 5 síntomas estipulado por el DSM-5. Se sugiere contrastar con la historia infantil retrospectiva para corroborar el inicio temprano." if (criterio_inat or criterio_hi) else "El reporte del informante no alcanza el umbral diagnóstico de 5 síntomas activos en el funcionamiento cotidiano adulto.")
    )
    return float(total_pd), subscales_dict, classification, interpretation


# =========================================================================
# 1.3 WURS RETROSPECTIVO PARA PADRES (WENDER UTAH RATING SCALE - 25 ÍTEMS)
# =========================================================================
def process_wurs_scoring(answers):
    """
    WURS (Wender Utah Rating Scale - 25 ítems - Ward, Wender & Reimherr, 1993)
    Evaluación retrospectiva cumplimentada por los padres sobre la infancia del adulto (6 a 10 años).
    Escala Likert: 0=Nada/Casi nada, 1=Levemente, 2=Moderadamente, 3=Bastante, 4=Mucho/Severamente.
    Rango total: 0 a 100 puntos.
    Puntos de corte validados:
      < 36 pts: Rango promedio neurotípico en la infancia.
      36 - 45 pts: Zona intermedia / Sospecha moderada de TDAH infantil.
      >= 46 pts: Punto de corte clínico oficial (sensibilidad ~86%, especificidad ~96%).
    """
    ans_map = _extract_answer_map(answers)
    total_score = sum(ans_map.get(i, 0) for i in range(1, 26))
    
    inat_items = [2, 5, 7, 15, 16, 17, 22]       # 7 ítems (0-28 pts)
    hyper_items = [1, 4, 13, 14, 21]             # 5 ítems (0-20 pts)
    emot_items = [3, 8, 9, 11, 12, 18, 19, 20, 24, 25] # 10 ítems (0-40 pts)
    social_items = [6, 10, 23]                   # 3 ítems (0-12 pts)
    
    inat_score = sum(ans_map.get(i, 0) for i in inat_items)
    hyper_score = sum(ans_map.get(i, 0) for i in hyper_items)
    emot_score = sum(ans_map.get(i, 0) for i in emot_items)
    social_score = sum(ans_map.get(i, 0) for i in social_items)
    
    if total_score >= 46:
        classification = "Fuerte Concordancia con Antecedentes Infantiles de TDAH (WURS >= 46)"
        alerta = "severo"
        crit = "Punto de corte clínico oficial superado (Sensibilidad ~86%, Especificidad ~96%)"
    elif total_score >= 36:
        classification = "Sospecha Moderada de Sintomatología TDAH en la Niñez (36-45 pts)"
        alerta = "moderado"
        crit = "Presencia de rasgos infantiles significativos en zona límite diagnóstica"
    else:
        classification = "Historial Infantil dentro de Límites Neurotípicos (< 36 pts)"
        alerta = "normal"
        crit = "Sin indicadores significativos de TDAH en la etapa de 6 a 10 años"
        
    subscales_dict = {
        "Desatención e Inatención Escolar (7 ítems)": {
            "pd": f"{inat_score} / 28",
            "baremo": "Corte sugerido >= 14",
            "nivel": "Elevado" if inat_score >= 14 else ("Moderado" if inat_score >= 9 else "Normal"),
            "criterio": "Dificultades notorias de concentración y tareas escolares en primaria" if inat_score >= 14 else "Parámetros habituales",
            "alerta": "severo" if inat_score >= 14 else ("moderado" if inat_score >= 9 else "normal")
        },
        "Hiperactividad, Inquietud e Impulsividad (5 ítems)": {
            "pd": f"{hyper_score} / 20",
            "baremo": "Corte sugerido >= 10",
            "nivel": "Elevado" if hyper_score >= 10 else ("Moderado" if hyper_score >= 6 else "Normal"),
            "criterio": "Inquietud motriz constante y falta de autocontrol en la niñez" if hyper_score >= 10 else "Parámetros habituales",
            "alerta": "severo" if hyper_score >= 10 else ("moderado" if hyper_score >= 6 else "normal")
        },
        "Desregulación Emocional y Frustración (10 ítems)": {
            "pd": f"{emot_score} / 40",
            "baremo": "Corte sugerido >= 18",
            "nivel": "Elevado" if emot_score >= 18 else ("Moderado" if emot_score >= 11 else "Normal"),
            "criterio": "Baja tolerancia a la frustración, mal genio y rabietas en la infancia" if emot_score >= 18 else "Parámetros habituales",
            "alerta": "severo" if emot_score >= 18 else ("moderado" if emot_score >= 11 else "normal")
        },
        "Conducta y Adaptación Social (3 ítems)": {
            "pd": f"{social_score} / 12",
            "baremo": "Corte sugerido >= 6",
            "nivel": "Elevado" if social_score >= 6 else "Normal",
            "criterio": "Conflictos escolares o problemas de integración con pares" if social_score >= 6 else "Parámetros habituales",
            "alerta": "severo" if social_score >= 6 else "normal"
        },
        "Puntuación Global Wender Utah (WURS Total)": {
            "pd": f"{total_score} / 100",
            "baremo": "Punto de Corte Oficial >= 46 pts (Ward et al.)",
            "nivel": classification,
            "criterio": crit,
            "alerta": alerta
        }
    }
    
    interpretation = (
        f"INFORME RETROSPECTIVO DE TDAH INFANTIL WURS (WENDER UTAH RATING SCALE):\n"
        f"• Puntuación Total Directa: {total_score} / 100 puntos.\n"
        f"• Clasificación Clínica según Baremo: {classification}.\n"
        f"• Punto de Corte Clínico Oficial: 46 puntos (establecido por Ward, Wender y Reimherr).\n\n"
        f"Desglose de Dimensiones en la Infancia (6 a 10 años):\n"
        f"  - Desatención e Inatención Escolar: {inat_score}/28 pts ({subscales_dict['Desatención e Inatención Escolar (7 ítems)']['nivel']})\n"
        f"  - Hiperactividad e Impulsividad: {hyper_score}/20 pts ({subscales_dict['Hiperactividad, Inquietud e Impulsividad (5 ítems)']['nivel']})\n"
        f"  - Desregulación Emocional: {emot_score}/40 pts ({subscales_dict['Desregulación Emocional y Frustración (10 ítems)']['nivel']})\n"
        f"  - Conducta y Adaptación Social: {social_score}/12 pts ({subscales_dict['Conducta y Adaptación Social (3 ítems)']['nivel']})\n\n"
        f"Conclusión Clínica Retrospectiva: "
        + (f"El reporte de los padres confirma retrospectivamente la presencia de un cuadro infantil plenamente compatible con el Trastorno por Déficit de Atención e Hiperactividad, cumpliendo de forma robusta con el criterio diagnóstico DSM-5 de inicio de síntomas previo a los 12 años." if total_score >= 46 else ("Se reportan algunas dificultades atencionales o conductuales leves en la niñez, pero sin alcanzar el umbral de significación retrospectiva para TDAH infantil." if total_score >= 36 else "El recuerdo parental sitúa el desarrollo del consultante entre los 6 y 10 años dentro de los parámetros neurotípicos."))
    )
    return float(total_score), subscales_dict, classification, interpretation


# =========================================================================
# 2. BDI-II (INVENTARIO DE DEPRESIÓN DE BECK - SEGUNDA EDICIÓN)
# =========================================================================
def process_bdi2_scoring(answers):
    """
    Inventario de Depresión de Beck - Segunda Edición (BDI-II)
    21 ítems, rango 0 a 63 puntos.
    Baremos Oficiales de Beck:
      0 - 13: Depresión Mínima (Dentro de límites normales)
      14 - 19: Depresión Leve
      20 - 28: Depresión Moderada
      29 - 63: Depresión Grave / Severa
    Alerta Crítica: Ítem 9 (Ideación Suicida).
    """
    ans_map = _extract_answer_map(answers)
    total_score = sum(ans_map.get(i, 0) for i in range(1, 22))
    
    cog_items = list(range(1, 14))
    som_items = list(range(14, 22))
    score_cog = sum(ans_map.get(i, 0) for i in cog_items)
    score_som = sum(ans_map.get(i, 0) for i in som_items)
    
    item_9 = ans_map.get(9, 0)
    suicide_alert = item_9 > 0
    
    if total_score <= 13:
        classification = "Depresión Mínima (Normal)"
        alerta = "normal"
    elif total_score <= 19:
        classification = "Depresión Leve"
        alerta = "leve"
    elif total_score <= 28:
        classification = "Depresión Moderada"
        alerta = "moderado"
    else:
        classification = "Depresión Grave"
        alerta = "severo"
        
    suicide_text = ""
    if item_9 == 1:
        suicide_text = "⚠️ ATENCIÓN: Puntuó 1 en Ítem 9 (Tiene pensamientos de suicidio, pero sin intención inmediata)."
    elif item_9 == 2:
        suicide_text = "🚨 ALERTA CLÍNICA: Puntuó 2 en Ítem 9 (Desea quitarse la vida). Requiere evaluación inmediata de riesgo suicida."
    elif item_9 == 3:
        suicide_text = "🚨 URGENCIA VITAL: Puntuó 3 en Ítem 9 (Se quitaría la vida si tuviera oportunidad). Activar protocolo de contención y seguridad."

    subscales_dict = {
        "Puntuación Global BDI-II": {
            "pd": f"{total_score} / 63",
            "baremo": "0-13 Mínima, 14-19 Leve, 20-28 Moderada, 29-63 Grave",
            "nivel": classification,
            "criterio": f"Rango clínico de {classification.lower()}",
            "alerta": alerta
        },
        "Factor Cognitivo-Afectivo (Ítems 1-13)": {
            "pd": f"{score_cog} / 39",
            "baremo": "Tristeza, pesimismo, fracaso, culpa, autocrítica y desvalorización",
            "nivel": "Elevado" if score_cog >= 18 else ("Moderado" if score_cog >= 10 else "Bajo"),
            "criterio": "Afectación cognitiva depresiva presente" if score_cog >= 10 else "Dentro de parámetros esperados",
            "alerta": "severo" if score_cog >= 18 else ("moderado" if score_cog >= 10 else "normal")
        },
        "Factor Somático-Vegetativo (Ítems 14-21)": {
            "pd": f"{score_som} / 24",
            "baremo": "Patrón de sueño, fatiga, apetito, concentración y libido",
            "nivel": "Elevado" if score_som >= 12 else ("Moderado" if score_som >= 7 else "Bajo"),
            "criterio": "Afectación neurovegetativa relevante" if score_som >= 7 else "Dentro de parámetros esperados",
            "alerta": "severo" if score_som >= 12 else ("moderado" if score_som >= 7 else "normal")
        }
    }
    
    if suicide_alert:
        subscales_dict["Alerta de Riesgo de Suicidio (Ítem 9)"] = {
            "pd": f"{item_9} / 3",
            "baremo": "0 = Ausente, >= 1 = Alerta clínica obligatoria",
            "nivel": "ALERTA RIESGO SUICIDA",
            "criterio": suicide_text,
            "alerta": "severo"
        }

    interpretation = (
        f"INFORME DEL INVENTARIO DE DEPRESIÓN DE BECK (BDI-II):\n"
        f"• Puntuación Directa Total: {total_score} / 63 puntos.\n"
        f"• Clasificación Diagnóstica según Baremo: {classification}.\n"
        f"• Dimensión Cognitivo-Afectiva: {score_cog} / 39 pts.\n"
        f"• Dimensión Somático-Vegetativa: {score_som} / 24 pts.\n"
    )
    if suicide_text:
        interpretation += f"\n{suicide_text}\n"
    interpretation += (
        f"\nConclusión Terapéutica: El consultante presenta un cuadro de {classification.lower()}. "
        + ("Se recomienda abordaje psicoterapéutico focalizado en reestructuración de pensamientos automáticos disfuncionales, activación conductual y regulación afectiva." if total_score >= 14 else "No se aprecian indicadores clínicamente significativos de depresión en la actualidad.")
    )
    
    return float(total_score), subscales_dict, classification, interpretation


# =========================================================================
# 3. BAI (INVENTARIO DE ANSIEDAD DE BECK)
# =========================================================================
def process_bai_scoring(answers):
    """
    Inventario de Ansiedad de Beck (BAI)
    21 ítems, rango 0 a 63 puntos.
    Baremos Oficiales de Beck:
      0 - 7: Ansiedad Mínima
      8 - 15: Ansiedad Leve
      16 - 25: Ansiedad Moderada
      26 - 63: Ansiedad Grave
    """
    ans_map = _extract_answer_map(answers)
    total_score = sum(ans_map.get(i, 0) for i in range(1, 22))
    
    somatic_items = [1, 2, 3, 6, 7, 8, 12, 13, 19, 20, 21]
    subjective_items = [4, 5, 9, 10, 11, 14, 15, 16, 17, 18]
    score_som = sum(ans_map.get(i, 0) for i in somatic_items)
    score_sub = sum(ans_map.get(i, 0) for i in subjective_items)
    
    if total_score <= 7:
        classification = "Ansiedad Mínima"
        alerta = "normal"
    elif total_score <= 15:
        classification = "Ansiedad Leve"
        alerta = "leve"
    elif total_score <= 25:
        classification = "Ansiedad Moderada"
        alerta = "moderado"
    else:
        classification = "Ansiedad Grave"
        alerta = "severo"

    subscales_dict = {
        "Puntuación Global BAI": {
            "pd": f"{total_score} / 63",
            "baremo": "0-7 Mínima, 8-15 Leve, 16-25 Moderada, 26-63 Grave",
            "nivel": classification,
            "criterio": f"Rango clínico de {classification.lower()}",
            "alerta": alerta
        },
        "Síntomas Somáticos / Neurovegetativos": {
            "pd": f"{score_som} / 33",
            "baremo": "Palpitaciones, temblores, sofocos, respiración agitada y tensión",
            "nivel": "Elevado" if score_som >= 15 else ("Moderado" if score_som >= 8 else "Bajo"),
            "criterio": "Hiperactivación autonómica presente" if score_som >= 8 else "Dentro de parámetros esperados",
            "alerta": "severo" if score_som >= 15 else ("moderado" if score_som >= 8 else "normal")
        },
        "Síntomas Subjetivos y Cognitivos": {
            "pd": f"{score_sub} / 30",
            "baremo": "Miedo a perder el control, temor a morir, aprensión y nerviosismo",
            "nivel": "Elevado" if score_sub >= 14 else ("Moderado" if score_sub >= 7 else "Bajo"),
            "criterio": "Rumiación ansiosa y cognición catastrófica" if score_sub >= 7 else "Dentro de parámetros esperados",
            "alerta": "severo" if score_sub >= 14 else ("moderado" if score_sub >= 7 else "normal")
        }
    }
    
    interpretation = (
        f"INFORME DEL INVENTARIO DE ANSIEDAD DE BECK (BAI):\n"
        f"• Puntuación Directa Total: {total_score} / 63 puntos.\n"
        f"• Clasificación Diagnóstica según Baremo: {classification}.\n"
        f"• Reactividad Somática: {score_som} / 33 pts.\n"
        f"• Componente Cognitivo/Pánico: {score_sub} / 30 pts.\n\n"
        f"Conclusión Terapéutica: El paciente manifiesta un nivel de {classification.lower()}. "
        + ("Se evidencian respuestas fisiológicas y cognitivas de alerta elevada que ameritan entrenamiento en técnicas de respiración diafragmática, desensibilización y manejo de la activación autonómica." if total_score >= 16 else "No se observan niveles de ansiedad clínicamente desadaptativos en este momento.")
    )
    return float(total_score), subscales_dict, classification, interpretation


# =========================================================================
# 4. AQ (COCIENTE DE ESPECTRO AUTISTA - BARON-COHEN)
# =========================================================================
def process_aq_scoring(answers):
    """
    Cociente de Espectro Autista (AQ - Baron-Cohen et al., 2001)
    50 ítems, 5 subescalas de 10 ítems cada una.
    Punto de corte clínico oficial: >= 32 puntos (80% sensibilidad/especificidad en TEA adultos).
    Rango 0 a 50 puntos.
    """
    ans_map = _extract_answer_map(answers)
    agree_items = {2, 4, 5, 6, 7, 9, 12, 13, 16, 18, 19, 20, 21, 22, 23, 26, 33, 35, 39, 41, 42, 43, 45, 46}
    disagree_items = {1, 3, 8, 10, 11, 14, 15, 17, 24, 25, 27, 28, 29, 30, 31, 32, 34, 36, 37, 38, 40, 44, 47, 48, 49, 50}
    
    subscales_map = {
        "Habilidades Sociales": [1, 11, 13, 15, 22, 36, 44, 45, 47, 48],
        "Cambio de Atención / Flexibilidad": [2, 4, 10, 16, 25, 32, 34, 37, 43, 46],
        "Atención a los Detalles": [5, 6, 9, 12, 19, 23, 28, 29, 30, 49],
        "Comunicación Social": [7, 18, 26, 27, 31, 33, 35, 38, 39, 50],
        "Imaginación": [3, 8, 14, 17, 20, 21, 24, 40, 41, 42]
    }
    
    scored_items = {}
    for i in range(1, 51):
        resp = ans_map.get(i, 0)
        if i in agree_items:
            scored_items[i] = 1 if resp in (1, 2) else 0
        elif i in disagree_items:
            scored_items[i] = 1 if resp in (3, 4) else 0
        else:
            scored_items[i] = 0
            
    total_score = sum(scored_items.values())
    
    subscales_dict = {}
    for sub_name, item_list in subscales_map.items():
        sub_score = sum(scored_items.get(it, 0) for it in item_list)
        subscales_dict[sub_name] = {
            "pd": f"{sub_score} / 10",
            "baremo": "Corte sugerido >= 6",
            "nivel": "Elevado" if sub_score >= 6 else ("Moderado" if sub_score >= 4 else "Bajo"),
            "criterio": "Rasgos característicos presentes" if sub_score >= 6 else "Parámetros habituales",
            "alerta": "severo" if sub_score >= 6 else ("moderado" if sub_score >= 4 else "normal")
        }
        
    if total_score >= 32:
        classification = "Compatible con Rasgos del Espectro Autista (AQ >= 32)"
        alerta = "severo"
        crit = "Punto de corte clínico alcanzado (Sensibilidad ~80%)"
    elif total_score >= 26:
        classification = "Rasgos Autistas Moderados / Zona Intermedia (AQ 26-31)"
        alerta = "moderado"
        crit = "Presencia de rasgos moderados sin cumplir umbral diagnóstico completo"
    else:
        classification = "Dentro del Rango Neurotípico (AQ < 26)"
        alerta = "normal"
        crit = "Sin indicadores significativos de TEA según el baremo de Baron-Cohen"
        
    subscales_dict["Cociente de Espectro Autista (Total AQ)"] = {
        "pd": f"{total_score} / 50",
        "baremo": "Corte Clínico Oficial >= 32 pts (Baron-Cohen)",
        "nivel": classification,
        "criterio": crit,
        "alerta": alerta
    }
    
    interpretation = (
        f"INFORME DEL COCIENTE DE ESPECTRO AUTISTA (AQ - BARON-COHEN):\n"
        f"• Puntuación Total Directa: {total_score} / 50 puntos.\n"
        f"• Clasificación Clínica según Baremo: {classification}.\n"
        f"• Umbral Clínico Oficial: 32 puntos (el 80% de adultos con TEA obtienen >= 32 frente a solo el 2% del grupo neurotípico de control).\n\n"
        f"Desglose de Subescalas:\n"
        + "\n".join([f"  - {k}: {v['pd']} ({v['nivel']})" for k, v in subscales_dict.items() if k != "Cociente de Espectro Autista (Total AQ)"])
        + f"\n\nConclusión Psicométrica: {'El perfil obtenido sugiere una coincidencia sustancial con el fenotipo del espectro autista en adultos. Se recomienda complementar con entrevista clínica del desarrollo (ADI-R / ADOS-2) para formalizar la evaluación diagnóstica.' if total_score >= 32 else 'Las respuestas se sitúan dentro de la variabilidad neurotípica sin superar el punto de corte diagnóstico.'}"
    )
    return float(total_score), subscales_dict, classification, interpretation


# =========================================================================
# 4.1 AQ RETROSPECTIVO INFORMANTES (PADRES / CUIDADORES)
# =========================================================================
def process_aq_retro_scoring(answers):
    """
    AQ - Versión Retrospectiva para Informantes (Padres / Cuidadores) (Baron-Cohen et al., 2001)
    50 ítems tipo Likert (1 a 4) + 5 preguntas clínicas cualitativas abiertas (51 a 55 / A a E).
    5 subescalas de 10 ítems cada una.
    Puntuación Total de 0 a 50 puntos.
    Puntos de corte clínicos:
      0 - 21: Rango promedio neurotípico
      22 - 25: Rasgos leves / Fenotipo Ampliado del Autismo (BAP)
      26 - 31: Puntuación clínica significativa en infancia/adolescencia
      32 - 50: Punto de corte clínico estándar TEA (Baron-Cohen et al.)
    """
    ans_map = _extract_answer_map(answers)
    agree_items = {2, 4, 5, 6, 7, 9, 12, 13, 16, 18, 19, 20, 21, 22, 23, 26, 32, 34, 38, 40, 41, 42, 44, 45, 48}
    disagree_items = {1, 3, 8, 10, 11, 14, 15, 17, 24, 25, 27, 28, 29, 30, 31, 33, 35, 36, 37, 39, 43, 46, 47, 49, 50}
    
    subscales_map = {
        "Habilidades Sociales": [1, 11, 13, 15, 22, 36, 44, 45, 47, 48],
        "Cambio de Atención (Flexibilidad)": [2, 4, 10, 16, 25, 32, 34, 37, 43, 46],
        "Atención al Detalle": [5, 6, 9, 12, 19, 23, 28, 29, 30, 49],
        "Comunicación Pragmática": [7, 17, 18, 26, 27, 31, 33, 35, 38, 39],
        "Imaginación y Empatía": [3, 8, 14, 20, 21, 24, 40, 41, 42, 50]
    }
    
    scored_items = {}
    for i in range(1, 51):
        resp = ans_map.get(i, 0)
        try:
            resp_int = int(resp)
        except (ValueError, TypeError):
            resp_int = 0
            
        if i in agree_items:
            scored_items[i] = 1 if resp_int in (1, 2) else 0
        elif i in disagree_items:
            scored_items[i] = 1 if resp_int in (3, 4) else 0
        else:
            scored_items[i] = 0
            
    total_score = sum(scored_items.values())
    
    subscales_dict = {}
    for sub_name, item_list in subscales_map.items():
        sub_score = sum(scored_items.get(it, 0) for it in item_list)
        subscales_dict[sub_name] = {
            "pd": f"{sub_score} / 10",
            "baremo": "Corte sugerido >= 6",
            "nivel": "Elevado" if sub_score >= 6 else ("Moderado" if sub_score >= 4 else "Bajo"),
            "criterio": "Rasgos característicos presentes en infancia/adolescencia" if sub_score >= 6 else "Parámetros habituales",
            "alerta": "severo" if sub_score >= 6 else ("moderado" if sub_score >= 4 else "normal")
        }
        
    if total_score >= 32:
        classification = "Elevada Concordancia con Espectro Autista Retrospectivo (AQ >= 32)"
        alerta = "severo"
        crit = "Punto de corte clínico estándar alcanzado (79.3% sensibilidad en TEA)"
    elif total_score >= 26:
        classification = "Indicadores Clínicos Significativos en Infancia/Adolescencia (AQ 26-31)"
        alerta = "moderado"
        crit = "Presencia de rasgos considerables que justifican profundización diagnóstica"
    elif total_score >= 22:
        classification = "Rasgos Autistas Leves / Fenotipo Ampliado (BAP) (AQ 22-25)"
        alerta = "moderado"
        crit = "Rasgos limítrofes o sutiles en el desarrollo temprano"
    else:
        classification = "Rango Promedio Neurotípico Retrospectivo (AQ < 22)"
        alerta = "normal"
        crit = "Sin indicadores significativos de TEA según el reporte de informantes"
        
    subscales_dict["Cociente de Espectro Autista Retrospectivo (Total AQ)"] = {
        "pd": f"{total_score} / 50",
        "baremo": "Corte Clínico Oficial >= 32 pts (Baron-Cohen)",
        "nivel": classification,
        "criterio": crit,
        "alerta": alerta
    }

    # Respuestas cualitativas abiertas (51-55)
    open_questions_labels = {
        51: "A. Hitos del Neurodesarrollo y Primeros Años (0-4 años)",
        52: "B. Estilo de Juego e Imaginación (4-10 años)",
        53: "C. Reactividad y Sensibilidad Sensorial",
        54: "D. Intereses Especiales y Pasiones Absorbentes",
        55: "E. Adaptación Escolar, Socialización y Manejo del Estrés"
    }
    raw_dict = answers if isinstance(answers, dict) else {}
    open_texts = []
    for q_num, q_label in open_questions_labels.items():
        ans_val = raw_dict.get(q_num) or raw_dict.get(str(q_num))
        if ans_val and str(ans_val).strip():
            open_texts.append(f"• {q_label}:\n  \"{str(ans_val).strip()}\"")
            
    qual_section = ""
    if open_texts:
        qual_section = "\n\nRespuestas Cualitativas de los Informantes (Padres / Cuidadores):\n" + "\n\n".join(open_texts)
    
    interpretation = (
        f"INFORME DEL COCIENTE DE ESPECTRO AUTISTA - VERSIÓN RETROSPECTIVA INFORMANTES (AQ):\n"
        f"• Puntuación Total Directa: {total_score} / 50 puntos.\n"
        f"• Clasificación Clínica según Baremo: {classification}.\n"
        f"• Punto de Corte Clínico Oficial: 32 puntos (Baron-Cohen et al.). Rango 0-21 Neurotípico, 22-25 Fenotipo Ampliado (BAP), 26-31 Rasgos Significativos, >=32 Punto de Corte TEA.\n\n"
        f"Desglose de Subescalas (0 a 10 puntos cada una):\n"
        + "\n".join([f"  - {k}: {v['pd']} ({v['nivel']})" for k, v in subscales_dict.items() if k != "Cociente de Espectro Autista Retrospectivo (Total AQ)"])
        + f"\n\nConclusión Psicométrica Retrospectiva: {'El reporte retrospectivo de los padres/cuidadores sobre la infancia y adolescencia refleja una presencia muy alta de rasgos compatibles con el fenotipo del espectro autista. Se recomienda contrastar con la anamnesis del desarrollo (ADI-R / entrevista retrospectiva) y la valoración clínica directa del consultante.' if total_score >= 32 else ('Se observan rasgos significativos en la historia evolutiva temprana que merecen correlación clínica detallada.' if total_score >= 26 else 'El reporte de los informantes se ubica dentro de la variabilidad típica del neurodesarrollo.')}"
        + qual_section
    )
    return float(total_score), subscales_dict, classification, interpretation


# =========================================================================
# 5. CAT-Q (CAMOUFLAGING AUTISTIC TRAITS QUESTIONNAIRE)
# =========================================================================
def process_catq_scoring(answers):
    """
    CAT-Q (Hull et al., 2019)
    25 ítems, escala Likert 1 a 7.
    Ítems inversos: 3, 12, 19, 22, 24 (invertidos: 8 - valor).
    Corte clínico: >= 100 puntos indica camuflaje autista significativo.
    """
    ans_map = _extract_answer_map(answers)
    reversed_items = {3, 12, 19, 22, 24}
    scored = {}
    for i in range(1, 26):
        val = ans_map.get(i, 4)
        if i in reversed_items:
            scored[i] = 8 - val
        else:
            scored[i] = val
            
    comp_items = [1, 4, 5, 8, 11, 14, 17, 20, 23]
    mask_items = [2, 6, 9, 12, 15, 18, 21, 24]
    asim_items = [3, 7, 10, 13, 16, 19, 22, 25]
    
    comp_score = sum(scored.get(i, 0) for i in comp_items)
    mask_score = sum(scored.get(i, 0) for i in mask_items)
    asim_score = sum(scored.get(i, 0) for i in asim_items)
    total_score = comp_score + mask_score + asim_score
    
    is_high = total_score >= 100
    classification = "Camuflaje Autista Significativo (CAT-Q >= 100)" if is_high else "Camuflaje dentro de Parámetros Típicos (< 100)"
    
    subscales_dict = {
        "Compensación (Estrategias Sociales Activas)": {
            "pd": f"{comp_score} / 63",
            "baremo": "Media autista: ~42 pts (9 ítems)",
            "nivel": "Elevado" if comp_score >= 42 else ("Moderado" if comp_score >= 30 else "Bajo"),
            "criterio": "Uso de guiones sociales aprendidos y copia de conductas" if comp_score >= 42 else "Estrategias habituales",
            "alerta": "severo" if comp_score >= 42 else ("moderado" if comp_score >= 30 else "normal")
        },
        "Enmascaramiento (Ocultamiento de Rasgos)": {
            "pd": f"{mask_score} / 56",
            "baremo": "Media autista: ~38 pts (8 ítems)",
            "nivel": "Elevado" if mask_score >= 38 else ("Moderado" if mask_score >= 26 else "Bajo"),
            "criterio": "Supresión de estereotipias y forzado de mirada" if mask_score >= 38 else "Normal",
            "alerta": "severo" if mask_score >= 38 else ("moderado" if mask_score >= 26 else "normal")
        },
        "Asimilación (Adaptación y Mimetismo Grupal)": {
            "pd": f"{asim_score} / 56",
            "baremo": "Media autista: ~40 pts (8 ítems)",
            "nivel": "Elevado" if asim_score >= 40 else ("Moderado" if asim_score >= 28 else "Bajo"),
            "criterio": "Sobreesfuerzo por encajar e interpretar un personaje" if asim_score >= 40 else "Normal",
            "alerta": "severo" if asim_score >= 40 else ("moderado" if asim_score >= 28 else "normal")
        },
        "Puntuación Total de Camuflaje (CAT-Q)": {
            "pd": f"{total_score} / 175",
            "baremo": "Corte Clínico Hull et al. >= 100 pts",
            "nivel": "Elevado / Significativo" if is_high else "Dentro de Parámetros Típicos",
            "criterio": classification,
            "alerta": "severo" if is_high else "normal"
        }
    }
    
    interpretation = (
        f"INFORME DEL CUESTIONARIO DE CAMUFLAJE DE RASGOS AUTISTAS (CAT-Q):\n"
        f"• Puntuación Total: {total_score} / 175 puntos.\n"
        f"• Clasificación Clínica: {classification}.\n"
        f"• Subescala Compensación: {comp_score}/63 pts.\n"
        f"• Subescala Enmascaramiento: {mask_score}/56 pts.\n"
        f"• Subescala Asimilación: {asim_score}/56 pts.\n\n"
        f"Conclusión Clínica: {'El puntaje evidencia un nivel de camuflaje y enmascaramiento social clínicamente relevante (>= 100 pts). Este patrón suele correlacionar con agotamiento crónico, fatiga social o burnout autista, enmascarando las dificultades nucleares del espectro.' if is_high else 'Los niveles de enmascaramiento no superan el punto de corte clínico.'}"
    )
    return float(total_score), subscales_dict, classification, interpretation


# =========================================================================
# 6. RAADS-R (RITVO AUTISM ASPERGER DIAGNOSTIC SCALE - REVISED)
# =========================================================================
def process_raads_scoring(answers):
    """
    RAADS-R (Ritvo et al., 2011)
    80 ítems, 4 subescalas. Opciones 0 a 3.
    17 ítems inversos (invertidos: 3 - valor).
    Corte clínico oficial: >= 65 puntos (Sensibilidad 97%, Especificidad 100% en TEA adultos).
    """
    ans_map = _extract_answer_map(answers)
    reversed_items = {3, 6, 11, 18, 23, 27, 33, 37, 43, 47, 52, 58, 63, 67, 72, 77, 80}
    
    soc_items = [1, 6, 8, 11, 14, 18, 20, 23, 26, 27, 31, 33, 37, 38, 39, 43, 44, 47, 48, 52, 53, 54, 58, 60, 61, 63, 64, 65, 68, 69, 70, 72, 74, 75, 76, 77, 78, 79, 80]
    leng_items = [2, 7, 15, 28, 35, 41, 57]
    circ_items = [9, 13, 16, 24, 30, 32, 40, 46, 49, 50, 56, 62, 66, 73]
    sensor_items = [3, 4, 5, 10, 12, 17, 19, 21, 22, 25, 29, 34, 36, 42, 45, 51, 55, 59, 67, 71]

    scored = {}
    for i in range(1, 81):
        raw = ans_map.get(i, 0)
        if i in reversed_items:
            scored[i] = 3 - raw if 0 <= raw <= 3 else 0
        else:
            scored[i] = raw
            
    soc_score = sum(scored.get(i, 0) for i in soc_items)
    leng_score = sum(scored.get(i, 0) for i in leng_items)
    circ_score = sum(scored.get(i, 0) for i in circ_items)
    sensor_score = sum(scored.get(i, 0) for i in sensor_items)
    total_score = soc_score + leng_score + circ_score + sensor_score
    
    is_positive = total_score >= 65
    classification = "Compatible con Espectro Autista (RAADS-R >= 65)" if is_positive else "Por Debajo del Umbral Clínico (RAADS-R < 65)"
    
    subscales_dict = {
        "Relaciones Sociales (39 ítems)": {
            "pd": f"{soc_score} / 117",
            "baremo": "Corte orientativo >= 31",
            "nivel": "Elevado" if soc_score >= 31 else "Normal",
            "criterio": "Dificultades en interacción y reciprocidad social" if soc_score >= 31 else "Dentro de parámetros típicos",
            "alerta": "severo" if soc_score >= 31 else "normal"
        },
        "Lenguaje y Comunicación (7 ítems)": {
            "pd": f"{leng_score} / 21",
            "baremo": "Corte orientativo >= 4",
            "nivel": "Elevado" if leng_score >= 4 else "Normal",
            "criterio": "Pensamiento literal, dificultades con metáforas y pragmática" if leng_score >= 4 else "Dentro de parámetros típicos",
            "alerta": "severo" if leng_score >= 4 else "normal"
        },
        "Intereses Sensoriomotores (20 ítems)": {
            "pd": f"{sensor_score} / 60",
            "baremo": "Corte orientativo >= 16",
            "nivel": "Elevado" if sensor_score >= 16 else "Normal",
            "criterio": "Hipersensibilidad sensorial y conductas autoestimulatorias" if sensor_score >= 16 else "Normal",
            "alerta": "severo" if sensor_score >= 16 else "normal"
        },
        "Intereses Circunscritos (14 ítems)": {
            "pd": f"{circ_score} / 42",
            "baremo": "Corte orientativo >= 15",
            "nivel": "Elevado" if circ_score >= 15 else "Normal",
            "criterio": "Intereses fijos, profundos y necesidad de invariabilidad" if circ_score >= 15 else "Normal",
            "alerta": "severo" if circ_score >= 15 else "normal"
        },
        "Puntuación Total RAADS-R": {
            "pd": f"{total_score} / 240",
            "baremo": "Corte Clínico Ritvo >= 65 pts",
            "nivel": "Positivo para TEA" if is_positive else "Negativo / Subclínico",
            "criterio": classification,
            "alerta": "severo" if is_positive else "normal"
        }
    }
    
    interpretation = (
        f"INFORME DIAGNÓSTICO RAADS-R (RITVO AUTISM ASPERGER DIAGNOSTIC SCALE - REVISED):\n"
        f"• Puntuación Total: {total_score} / 240 puntos.\n"
        f"• Clasificación Clínica según Baremo: {classification}.\n"
        f"• Relaciones Sociales: {soc_score} / 117 pts (Corte >= 31).\n"
        f"• Lenguaje y Comunicación: {leng_score} / 21 pts (Corte >= 4).\n"
        f"• Intereses Sensoriomotores: {sensor_score} / 60 pts (Corte >= 16).\n"
        f"• Intereses Circunscritos: {circ_score} / 42 pts (Corte >= 15).\n\n"
        f"Conclusión Clínica: Ritvo et al. determinaron que una puntuación de 65 o más presenta una sensibilidad del 97% para identificar Trastorno del Espectro Autista en adultos. "
        + ("El perfil del consultante supera el umbral diagnóstico general, mostrando sintomatología característica en la trayectoria evolutiva." if is_positive else "El puntaje obtenido se ubica por debajo del corte diagnóstico.")
    )
    return float(total_score), subscales_dict, classification, interpretation


# =========================================================================
# 7. TCS (ESCALA DE CONGRUENCIA TRANSGÉNERO)
# =========================================================================
def process_tcs_scoring(answers):
    """
    Escala de Congruencia Transgénero (TCS - Kozee et al.)
    12 ítems, Likert 1 a 5.
    Ítems inversos: 2, 6, 8 (invertidos: 6 - valor).
    """
    ans_map = _extract_answer_map(answers)
    reversed_items = {2, 6, 8}
    scored = {}
    for i in range(1, 13):
        val = ans_map.get(i, 3)
        if i in reversed_items:
            scored[i] = 6 - val
        else:
            scored[i] = val
            
    app_score = sum(scored.get(i, 0) for i in range(1, 10))
    ident_score = sum(scored.get(i, 0) for i in range(10, 13))
    total_score = app_score + ident_score
    mean_total = round(total_score / 12, 2)
    mean_app = round(app_score / 9, 2)
    mean_ident = round(ident_score / 3, 2)
    
    if mean_total >= 4.0:
        classification = "Alta Congruencia y Afirmación de Género"
        alerta = "normal"
    elif mean_total >= 3.0:
        classification = "Congruencia de Género Moderada"
        alerta = "leve"
    else:
        classification = "Baja Congruencia / Discrepancia Identitaria Sentida"
        alerta = "severo"

    subscales_dict = {
        "Congruencia de Apariencia Física (Ítems 1-9)": {
            "pd": f"{app_score} / 45 (Media: {mean_app})",
            "baremo": "Rango 1.0 a 5.0 (Mayor puntaje = mayor comodidad con apariencia)",
            "nivel": "Alta" if mean_app >= 4.0 else ("Moderada" if mean_app >= 3.0 else "Baja"),
            "criterio": "Comodidad con la expresión y corporalidad externa",
            "alerta": "normal" if mean_app >= 3.5 else "moderado"
        },
        "Aceptación de la Identidad de Género (Ítems 10-12)": {
            "pd": f"{ident_score} / 15 (Media: {mean_ident})",
            "baremo": "Rango 1.0 a 5.0 (Mayor puntaje = mayor autoaceptación)",
            "nivel": "Alta" if mean_ident >= 4.0 else ("Moderada" if mean_ident >= 3.0 else "Baja"),
            "criterio": "Autoafirmación y orgullo en la propia identidad",
            "alerta": "normal" if mean_ident >= 3.5 else "moderado"
        },
        "Puntuación Global de Congruencia (TCS)": {
            "pd": f"{total_score} / 60 (Media: {mean_total} / 5.0)",
            "baremo": "Media global en escala Likert 1 a 5",
            "nivel": classification,
            "criterio": classification,
            "alerta": alerta
        }
    }
    
    interpretation = (
        f"INFORME DE LA ESCALA DE CONGRUENCIA TRANSGÉNERO (TCS):\n"
        f"• Puntuación Media Global: {mean_total} / 5.0 pts (Total bruto: {total_score} / 60).\n"
        f"• Clasificación según Baremo: {classification}.\n"
        f"• Dimensión Apariencia Física: Media de {mean_app} / 5.0.\n"
        f"• Dimensión Aceptación de la Identidad: Media de {mean_ident} / 5.0.\n\n"
        f"Conclusión Terapéutica: {'El consultante reporta altos niveles de congruencia entre su identidad sentida y su expresión física corporal.' if mean_total >= 4.0 else 'Se aprecian discrepancias entre la identidad sentida y la corporalidad/expresión social externa, sugiriendo acompañamiento afirmativo enfocado en bienestar y congruencia.'}"
    )
    return float(total_score), subscales_dict, classification, interpretation


# =========================================================================
# 8. UGDS-GS (ESCALA DE DISFORIA DE GÉNERO DE UTRECHT)
# =========================================================================
def process_ugds_scoring(answers):
    """
    UGDS-GS (McGuire et al., 2020)
    18 ítems, Likert 1 a 5.
    Ítems inversos: 2, 6, 10, 15, 16 (invertidos: 6 - valor).
    Corte clínico: >= 54 puntos indica disforia clínicamente significativa.
    """
    ans_map = _extract_answer_map(answers)
    reversed_items = {2, 6, 10, 15, 16}
    scored = {}
    for i in range(1, 19):
        val = ans_map.get(i, 3)
        if i in reversed_items:
            scored[i] = 6 - val
        else:
            scored[i] = val
            
    total_score = sum(scored.get(i, 0) for i in range(1, 19))
    is_dysphoria = total_score >= 54
    
    if total_score >= 65:
        classification = "Disforia de Género Significativa / Alta Intensidad"
        alerta = "severo"
    elif total_score >= 54:
        classification = "Disforia de Género Moderada (Corte Clínico Superado)"
        alerta = "moderado"
    else:
        classification = "Por Debajo del Umbral de Disforia Clínica (< 54 pts)"
        alerta = "normal"
        
    subscales_dict = {
        "Puntuación Total UGDS-GS": {
            "pd": f"{total_score} / 90",
            "baremo": "Corte Clínico >= 54 pts (McGuire et al.)",
            "nivel": classification,
            "criterio": "Indicativo de disforia clínica" if is_dysphoria else "Dentro del rango no disfórico",
            "alerta": alerta
        }
    }
    
    interpretation = (
        f"INFORME DE LA ESCALA DE DISFORIA DE GÉNERO DE UTRECHT (UGDS-GS):\n"
        f"• Puntuación Total Directa: {total_score} / 90 puntos.\n"
        f"• Clasificación Clínica según Baremo: {classification}.\n"
        f"• Punto de Corte Clínico: 54 puntos.\n\n"
        f"Conclusión Terapéutica: {'El puntaje obtenido supera el umbral clínico de disforia de género de Utrecht, indicando malestar significativo asociado a características sexuales o expectativas sociales. Se sugiere acompañamiento psicoterapéutico afirmativo de apoyo y validación.' if is_dysphoria else 'El puntaje se sitúa por debajo del umbral clínico de disforia de género.'}"
    )
    return float(total_score), subscales_dict, classification, interpretation


# =========================================================================
# 9. HOLLAND (TEST DE INTERESES VOCACIONALES RIASEC)
# =========================================================================
def process_holland_scoring(answers, db=None):
    """
    Test de Intereses Vocacionales de Holland (RIASEC)
    221 ítems categorizados en R, I, A, S, E, C.
    Genera el Código Holland de 3 letras (ej. 'SAE', 'IRE').
    """
    import sqlite3
    items = []
    try:
        con = db if db else sqlite3.connect('clinica.db')
        cur = con.cursor()
        cur.execute("SELECT items_json FROM tests_definiciones WHERE code = 'HOLLAND'")
        r = cur.fetchone()
        if r and r[0]:
            items = json.loads(r[0])
    except Exception:
        items = []

    ans_map = _extract_answer_map(answers)

    cat_names = {
        'R': 'Realista (Técnico / Práctico / Mecánico)',
        'I': 'Investigador (Científico / Analítico / Intelectual)',
        'A': 'Artístico (Creativo / Expresivo / Original)',
        'S': 'Social (Asistencial / Educativo / Empático)',
        'E': 'Emprendedor (Liderazgo / Persuasión / Negocios)',
        'C': 'Convencional (Organizado / Metódico / Administrativo)'
    }
    
    scores = {'R': 0, 'I': 0, 'A': 0, 'S': 0, 'E': 0, 'C': 0}
    max_scores = {'R': 0, 'I': 0, 'A': 0, 'S': 0, 'E': 0, 'C': 0}
    
    for it in items:
        num = it.get('num')
        cat = it.get('cat')
        if cat in scores:
            max_scores[cat] += 1
            if ans_map.get(num, 0) == 1:
                scores[cat] += 1
                
    sorted_cats = sorted(scores.items(), key=lambda x: x[1], reverse=True)
    holland_code = "".join([c[0] for c in sorted_cats[:3]])
    
    subscales_dict = {}
    for cat, score in sorted_cats:
        max_c = max_scores.get(cat, 1) or 1
        pct = round((score / max_c) * 100, 1)
        subscales_dict[cat_names[cat]] = {
            "pd": f"{score} / {max_c} ({pct}%)",
            "baremo": f"Dimensión Holland '{cat}'",
            "nivel": "Muy Alto" if pct >= 70 else ("Alto" if pct >= 50 else ("Medio" if pct >= 30 else "Bajo")),
            "criterio": f"Interés vocacional {pct}%",
            "alerta": "normal"
        }
        
    top_3_names = [f"{c[0]}: {cat_names[c[0]].split(' (')[0]}" for c in sorted_cats[:3]]
    classification = f"Código Holland RIASEC: {holland_code} ({' - '.join(top_3_names)})"
    
    total_score = sum(scores.values())
    interpretation = (
        f"INFORME DE INTERESES VOCACIONALES DE HOLLAND (RIASEC):\n"
        f"• Código de Tipología Vocacional Dominante: {holland_code}\n"
        f"• Áreas de Mayor Interés: {', '.join(top_3_names)}\n\n"
        f"Desglose del Perfil RIASEC:\n"
        + "\n".join([f"  - {cat_names[c[0]]}: {c[1]} pts ({round((c[1] / (max_scores.get(c[0], 1) or 1))*100, 1)}%)" for c in sorted_cats])
        + f"\n\nOrientación Vocacional: El código {holland_code} sugiere afinidad hacia carreras u ocupaciones en las que predominen las actividades de tipo {top_3_names[0]}, integradas con {top_3_names[1]} y {top_3_names[2]}."
    )
    return float(total_score), subscales_dict, classification, interpretation


# =========================================================================
# 10. TAS-20 (ESCALA DE ALEXITIMIA DE TORONTO - BAGBY, PARKER & TAYLOR)
# =========================================================================
def process_tas20_scoring(answers):
    """
    TAS-20 (Toronto Alexithymia Scale - Bagby, Parker & Taylor, 1994)
    20 ítems con escala Likert de 5 puntos (1 a 5).
    Ítems inversos: 4, 5, 10, 18, 19 (Puntuación invertida: 6 - valor).
    Subescalas:
    - F1: Dificultad para Identificar Sentimientos (DIF): ítems 1, 3, 6, 7, 9, 13, 14 (rango 7-35).
    - F2: Dificultad para Describir Sentimientos (DDF): ítems 2, 4, 11, 12, 17 (rango 5-25).
    - F3: Pensamiento Orientado Externamente (EOT): ítems 5, 8, 10, 15, 16, 18, 19, 20 (rango 8-40).
    Puntuación Total Directa: 20 a 100 pts.
    Puntos de corte oficiales:
    - <= 51: Sin Alexitimia (Normal)
    - 52 a 60: Alexitimia Posible / Límite
    - >= 61: Presencia Significativa de Alexitimia (Clínico)
    """
    ans_map = _extract_answer_map(answers)
    reverse_items = {4, 5, 10, 18, 19}
    
    scored_items = {}
    for i in range(1, 21):
        raw = ans_map.get(i, 3)
        if raw in (0, 1, 2, 3, 4) and max(ans_map.values(), default=0) <= 4:
            raw = raw + 1
        if raw < 1: raw = 1
        if raw > 5: raw = 5
        scored_items[i] = (6 - raw) if i in reverse_items else raw
        
    dif_items = [1, 3, 6, 7, 9, 13, 14]
    ddf_items = [2, 4, 11, 12, 17]
    eot_items = [5, 8, 10, 15, 16, 18, 19, 20]
    
    dif_score = sum(scored_items[i] for i in dif_items)
    ddf_score = sum(scored_items[i] for i in ddf_items)
    eot_score = sum(scored_items[i] for i in eot_items)
    total_score = dif_score + ddf_score + eot_score
    
    if total_score <= 51:
        classification = "Sin Alexitimia (Nivel Normal)"
        alerta = "normal"
        desc_global = "Puntuación dentro de la normalidad. La persona presenta adecuada capacidad para identificar, diferenciar y verbalizar sus estados afectivos, manteniendo un estilo introspectivo saludable."
    elif total_score <= 60:
        classification = "Alexitimia Posible / Zona Límite (Riesgo Moderado)"
        alerta = "moderado"
        desc_global = "Puntuación límite o intermedia. Sugiere dificultades moderadas para conectar con el mundo afectivo interno o verbalizar emociones en momentos de estrés o conflicto interpersonal."
    else:
        classification = "Presencia Significativa de Alexitimia (Criterio Clínico)"
        alerta = "severo"
        desc_global = "Puntuación con significación clínica elevada. Indica marcadas dificultades para identificar emociones, severa limitación para verbalizar sentimientos a otros y un estilo cognitivo predominantemente concreto y orientado al exterior."
        
    subscales_dict = {
        "Dificultad para Identificar Sentimientos (DIF)": {
            "pd": f"{dif_score} / 35",
            "nivel": "Elevado" if dif_score >= 22 else ("Moderado" if dif_score >= 15 else "Bajo / Adecuado"),
            "alerta": "severo" if dif_score >= 22 else ("moderado" if dif_score >= 15 else "normal"),
            "criterio": "Ítems 1, 3, 6, 7, 9, 13, 14"
        },
        "Dificultad para Describir Sentimientos (DDF)": {
            "pd": f"{ddf_score} / 25",
            "nivel": "Elevado" if ddf_score >= 16 else ("Moderado" if ddf_score >= 11 else "Bajo / Adecuado"),
            "alerta": "severo" if ddf_score >= 16 else ("moderado" if ddf_score >= 11 else "normal"),
            "criterio": "Ítems 2, 4, 11, 12, 17"
        },
        "Pensamiento Orientado Externamente (EOT)": {
            "pd": f"{eot_score} / 40",
            "nivel": "Elevado" if eot_score >= 25 else ("Moderado" if eot_score >= 18 else "Bajo / Adecuado"),
            "alerta": "severo" if eot_score >= 25 else ("moderado" if eot_score >= 18 else "normal"),
            "criterio": "Ítems 5, 8, 10, 15, 16, 18, 19, 20"
        },
        "Puntuación Total TAS-20": {
            "pd": f"{total_score} / 100",
            "nivel": classification,
            "alerta": alerta,
            "criterio": "Baremo de Bagby, Parker & Taylor (Corte <=51 / 52-60 / >=61)"
        }
    }
    
    interpretation = (
        f"INFORME PSICOMÉTRICO: ESCALA DE ALEXITIMIA DE TORONTO (TAS-20)\n\n"
        f"• Puntuación Total: {total_score}/100 pts\n"
        f"• Clasificación Clínica: {classification}\n\n"
        f"Interpretación Diagnóstica:\n{desc_global}\n\n"
        f"Desglose por Factores Dimensionales:\n"
        f"1. Dificultad para Identificar Sentimientos (DIF): {dif_score}/35 pts — Nivel {subscales_dict['Dificultad para Identificar Sentimientos (DIF)']['nivel']}.\n"
        f"2. Dificultad para Describir Sentimientos (DDF): {ddf_score}/25 pts — Nivel {subscales_dict['Dificultad para Describir Sentimientos (DDF)']['nivel']}.\n"
        f"3. Pensamiento Orientado Externamente (EOT): {eot_score}/40 pts — Nivel {subscales_dict['Pensamiento Orientado Externamente (EOT)']['nivel']}.\n\n"
        f"Sugerencias Clínicas: " + (
            "Se aconseja trabajar en psicoeducación emocional, conexión somatosensorial y ampliación del vocabulario afectivo para facilitar la regulación de las emociones."
            if total_score >= 52 else "Mantiene un perfil emocional funcional adecuado para el abordaje terapéutico regular."
        )
    )
    return float(total_score), subscales_dict, classification, interpretation


# =========================================================================
# 11. ERQ (CUESTIONARIO DE REGULACIÓN EMOCIONAL - GROSS & JOHN / CANALES)
# =========================================================================
def process_erq_scoring(answers, patient_info=None):
    """
    ERQ (Emotion Regulation Questionnaire - Gross & John, 2003 / Canales et al., 2022)
    10 ítems con escala Likert de 7 puntos (1 a 7).
    Subescalas:
    - Reevaluación Cognitiva (CR): ítems 1, 3, 5, 7, 8, 10 (rango 6 a 42).
    - Supresión Expresiva (ES): ítems 2, 4, 6, 9 (rango 4 a 28).
    Baremos normativos (Canales et al., 2022):
    - Reevaluación: Bajo <= 26, Promedio 27-34, Alto >= 35.
    - Supresión:
      * Hombres: Bajo <= 11, Promedio 12-19, Alto >= 20.
      * Mujeres: Bajo <= 9, Promedio 10-17, Alto >= 18.
    """
    ans_map = _extract_answer_map(answers)
    patient_info = patient_info or {}
    genero_str = (patient_info.get('genero') or '').strip().lower()
    is_male = genero_str in ['m', 'masculino', 'hombre', 'varon', 'varón'] or any(genero_str.startswith(g) for g in ['masc', 'homb', 'var'])
    is_female = genero_str in ['f', 'femenino', 'mujer'] or any(genero_str.startswith(g) for g in ['fem', 'muj'])
    
    scored_items = {}
    for i in range(1, 11):
        v = ans_map.get(i, 4)
        if v < 1: v = 1
        if v > 7: v = 7
        scored_items[i] = v
        
    cr_items = [1, 3, 5, 7, 8, 10]
    es_items = [2, 4, 6, 9]
    
    cr_score = sum(scored_items[i] for i in cr_items)
    es_score = sum(scored_items[i] for i in es_items)
    total_score = cr_score + es_score
    
    # Niveles Reevaluación
    if cr_score <= 26:
        cr_nivel = "Uso Bajo (Dificultad de Reevaluación Adaptativa)"
        cr_alerta = "moderado"
        cr_interp = "Tiende a experimentar dificultades para reformular cognitivamente las situaciones estresantes antes de que provoquen una respuesta emocional displacentera."
    elif cr_score <= 34:
        cr_nivel = "Uso Promedio / Normativo"
        cr_alerta = "normal"
        cr_interp = "Presenta un empleo habitual y adecuado de la reinterpretación cognitiva para amortiguar estados emocionales negativos o potenciar los positivos."
    else:
        cr_nivel = "Uso Alto / Frecuente (Estrategia Adaptativa)"
        cr_alerta = "normal"
        cr_interp = "Alta capacidad y disposición para modificar su perspectiva y pensamiento ante acontecimientos difíciles, manteniendo una buena autorregulación emocional."
        
    # Niveles Supresión (diferenciado por sexo)
    if is_female:
        if es_score <= 9:
            es_nivel = "Uso Bajo (Alta Expresividad Emocional)"
            es_alerta = "normal"
            es_desc = "Baja inhibición; expresa espontánea y saludablemente sus estados afectivos en sus interacciones."
        elif es_score <= 17:
            es_nivel = "Uso Promedio / Normativo"
            es_alerta = "normal"
            es_desc = "Nivel normativo de contención emocional acorde a los contextos interpersonales."
        else:
            es_nivel = "Uso Alto (Inhibición Expresiva Marcada)"
            es_alerta = "severo"
            es_desc = "Fuerte tendencia a ocultar e inhibir las emociones internas, lo cual se asocia con mayor sobrecarga alostática y menor intimidad relacional."
    elif is_male:
        if es_score <= 11:
            es_nivel = "Uso Bajo (Alta Expresividad Emocional)"
            es_alerta = "normal"
            es_desc = "Baja inhibición; expresa espontánea y abiertamente lo que experimenta internamente."
        elif es_score <= 19:
            es_nivel = "Uso Promedio / Normativo"
            es_alerta = "normal"
            es_desc = "Nivel normativo de contención emocional en consonancia con el promedio poblacional."
        else:
            es_nivel = "Uso Alto (Inhibición Expresiva Marcada)"
            es_alerta = "severo"
            es_desc = "Tendencia significativa a reprimir la expresión externa de emociones tanto positivas como negativas, pudiendo generar distanciamiento interpersonal o somatizaciones."
    else:
        if es_score <= 10:
            es_nivel = "Uso Bajo (Alta Expresividad Emocional)"
            es_alerta = "normal"
            es_desc = "Baja inhibición expresiva general."
        elif es_score <= 18:
            es_nivel = "Uso Promedio / Normativo"
            es_alerta = "normal"
            es_desc = "Nivel estándar de contención expresiva."
        else:
            es_nivel = "Uso Alto (Inhibición Emocional Marcada)"
            es_alerta = "severo"
            es_desc = "Tendencia relevante a sofocar la manifestación externa de las emociones."

    # Clasificación Global del Perfil
    es_alta = (es_score >= 18 if is_female else (es_score >= 20 if is_male else es_score >= 19))
    cr_alta = cr_score >= 27
    if cr_alta and not es_alta:
        classification = "Perfil Regulador Adaptativo (Alta Reevaluación / Baja Inhibición)"
    elif cr_alta and es_alta:
        classification = "Perfil Regulador Mixto (Estratégico pero con Inhibición Afectiva)"
    elif not cr_alta and es_alta:
        classification = "Perfil Desadaptativo / Supresor (Baja Flexibilidad y Alta Represión)"
    else:
        classification = "Perfil No Regulado / Reactivo (Baja Reevaluación y Baja Inhibición)"

    subscales_dict = {
        "Reevaluación Cognitiva (CR)": {
            "pd": f"{cr_score} / 42",
            "nivel": cr_nivel,
            "alerta": cr_alerta,
            "criterio": "Media pop: ~29.9 (Bajo <=26, Medio 27-34, Alto >=35)"
        },
        "Supresión Expresiva (ES)": {
            "pd": f"{es_score} / 28",
            "nivel": es_nivel,
            "alerta": es_alerta,
            "criterio": f"Baremo {'Mujeres' if is_female else ('Hombres' if is_male else 'General')}"
        },
        "Puntuación Global ERQ": {
            "pd": f"{total_score} / 70",
            "nivel": classification,
            "alerta": "moderado" if not cr_alta or es_alta else "normal",
            "criterio": "Gross & John / Canales et al."
        }
    }

    interpretation = (
        f"INFORME DEL CUESTIONARIO DE REGULACIÓN EMOCIONAL (ERQ):\n\n"
        f"• Perfil de Regulación Emocional: {classification}\n"
        f"• Baremo Aplicado: {'Baremo Femenino' if is_female else ('Baremo Masculino' if is_male else 'Baremo General')}\n\n"
        f"1. Reevaluación Cognitiva (CR): {cr_score}/42 pts — {cr_nivel}\n"
        f"   {cr_interp}\n\n"
        f"2. Supresión Expresiva (ES): {es_score}/28 pts — {es_nivel}\n"
        f"   {es_desc}\n\n"
        f"Recomendación Terapéutica: " + (
            "Se sugiere fortalecer la reestructuración cognitiva y desensibilizar el temor a la expresión emocional libre y asertiva."
            if not cr_alta or es_alta else "Perfil regulatorio adaptativo que favorece una adecuada resiliencia psicológica y salud relacional."
        )
    )
    return float(total_score), subscales_dict, classification, interpretation


# =========================================================================
# 12. TMMS-24 (TRAIT META-MOOD SCALE - FERNÁNDEZ-BERROCAL ET AL., 2004)
# =========================================================================
def process_tmms24_scoring(answers, patient_info=None):
    """
    TMMS-24 (Escala de Inteligencia Emocional Percibida - Salovey & Mayer / Fernández-Berrocal et al., 2004)
    24 ítems con escala Likert de 5 puntos (1 a 5).
    Subescalas (8 ítems cada una, rango 8 a 40):
    - Atención Emocional (ítems 1-8).
    - Claridad Emocional (ítems 9-16).
    - Reparación Emocional (ítems 17-24).
    Baremos normativos diferenciados por sexo (Fernández-Berrocal et al., 2004).
    """
    ans_map = _extract_answer_map(answers)
    patient_info = patient_info or {}
    genero_str = (patient_info.get('genero') or '').strip().lower()
    is_male = genero_str in ['m', 'masculino', 'hombre', 'varon', 'varón'] or any(genero_str.startswith(g) for g in ['masc', 'homb', 'var'])
    is_female = genero_str in ['f', 'femenino', 'mujer'] or any(genero_str.startswith(g) for g in ['fem', 'muj'])
    
    scored_items = {}
    for i in range(1, 25):
        v = ans_map.get(i, 3)
        if v < 1: v = 1
        if v > 5: v = 5
        scored_items[i] = v
        
    atencion_items = list(range(1, 9))
    claridad_items = list(range(9, 17))
    reparacion_items = list(range(17, 25))
    
    atencion_score = sum(scored_items[i] for i in atencion_items)
    claridad_score = sum(scored_items[i] for i in claridad_items)
    reparacion_score = sum(scored_items[i] for i in reparacion_items)
    total_score = atencion_score + claridad_score + reparacion_score
    
    # Baremos oficiales por sexo
    if is_female:
        if atencion_score < 24:
            atn_desc = "Debe mejorar su atención: presta poca atención a sus emociones"
            atn_alerta = "moderado"
        elif atencion_score <= 35:
            atn_desc = "Adecuada atención a sus emociones"
            atn_alerta = "normal"
        else:
            atn_desc = "Debe mejorar su atención: presta demasiada atención (posible hipervigilancia/rumiación)"
            atn_alerta = "moderado"
            
        if claridad_score < 23:
            cla_desc = "Debe mejorar su claridad: dificultad para comprender lo que siente"
            cla_alerta = "moderado"
        elif claridad_score <= 34:
            cla_desc = "Adecuada comprensión de sus estados emocionales"
            cla_alerta = "normal"
        else:
            cla_desc = "Excelente comprensión y claridad emocional"
            cla_alerta = "normal"
            
        if reparacion_score < 23:
            rep_desc = "Debe mejorar su capacidad de regulación / reparación emocional"
            rep_alerta = "moderado"
        elif reparacion_score <= 34:
            rep_desc = "Adecuada capacidad para reparar y regular estados de ánimo negativos"
            rep_alerta = "normal"
        else:
            rep_desc = "Excelente capacidad de regulación y optimismo reparador"
            rep_alerta = "normal"
            
    elif is_male:
        if atencion_score < 21:
            atn_desc = "Debe mejorar su atención: presta poca atención a sus emociones"
            atn_alerta = "moderado"
        elif atencion_score <= 32:
            atn_desc = "Adecuada atención a sus emociones"
            atn_alerta = "normal"
        else:
            atn_desc = "Debe mejorar su atención: presta demasiada atención (hipervigilancia/rumiación)"
            atn_alerta = "moderado"
            
        if claridad_score < 25:
            cla_desc = "Debe mejorar su claridad: dificultad para comprender lo que siente"
            cla_alerta = "moderado"
        elif claridad_score <= 35:
            cla_desc = "Adecuada comprensión de sus estados emocionales"
            cla_alerta = "normal"
        else:
            cla_desc = "Excelente comprensión y claridad emocional"
            cla_alerta = "normal"
            
        if reparacion_score < 23:
            rep_desc = "Debe mejorar su capacidad de regulación / reparación emocional"
            rep_alerta = "moderado"
        elif reparacion_score <= 35:
            rep_desc = "Adecuada capacidad para reparar y regular estados de ánimo negativos"
            rep_alerta = "normal"
        else:
            rep_desc = "Excelente capacidad de regulación y optimismo reparador"
            rep_alerta = "normal"
            
    else:
        if atencion_score < 22:
            atn_desc = "Poca atención a las emociones (Debe mejorar)"
            atn_alerta = "moderado"
        elif atencion_score <= 33:
            atn_desc = "Adecuada atención emocional"
            atn_alerta = "normal"
        else:
            atn_desc = "Demasiada atención emocional (Riesgo de rumiación)"
            atn_alerta = "moderado"

        if claridad_score < 24:
            cla_desc = "Baja claridad emocional (Debe mejorar)"
            cla_alerta = "moderado"
        elif claridad_score <= 34:
            cla_desc = "Adecuada claridad emocional"
            cla_alerta = "normal"
        else:
            cla_desc = "Excelente claridad emocional"
            cla_alerta = "normal"

        if reparacion_score < 23:
            rep_desc = "Baja capacidad de reparación (Debe mejorar)"
            rep_alerta = "moderado"
        elif reparacion_score <= 34:
            rep_desc = "Adecuada reparación emocional"
            rep_alerta = "normal"
        else:
            rep_desc = "Excelente capacidad de reparación emocional"
            rep_alerta = "normal"

    alertas_count = sum(1 for a in [atn_alerta, cla_alerta, rep_alerta] if a == 'moderado')
    if alertas_count == 0:
        classification = "Inteligencia Emocional Percibida Óptima y Equilibrada"
    elif alertas_count == 1:
        classification = "Inteligencia Emocional Percibida con Área Específica a Fortalecer"
    else:
        classification = "Dificultades en Inteligencia Emocional Percibida (Atención, Claridad o Regulación)"

    subscales_dict = {
        "Atención Emocional": {
            "pd": f"{atencion_score} / 40",
            "nivel": atn_desc,
            "alerta": atn_alerta,
            "criterio": "Baremo Fernández-Berrocal"
        },
        "Claridad Emocional": {
            "pd": f"{claridad_score} / 40",
            "nivel": cla_desc,
            "alerta": cla_alerta,
            "criterio": "Baremo Fernández-Berrocal"
        },
        "Reparación Emocional": {
            "pd": f"{reparacion_score} / 40",
            "nivel": rep_desc,
            "alerta": rep_alerta,
            "criterio": "Baremo Fernández-Berrocal"
        },
        "Puntuación Global TMMS-24": {
            "pd": f"{total_score} / 120",
            "nivel": classification,
            "alerta": "moderado" if alertas_count > 0 else "normal",
            "criterio": "Evaluación Perceptivo-Emocional"
        }
    }

    interpretation = (
        f"INFORME PSICOMÉTRICO: TRAIT META-MOOD SCALE-24 (TMMS-24)\n\n"
        f"• Puntuación Total Global: {total_score}/120 pts\n"
        f"• Diagnóstico del Perfil: {classification}\n"
        f"• Grupo de Baremo Aplicado: {'Norma Femenina' if is_female else ('Norma Masculina' if is_male else 'Norma Poblacional General')}\n\n"
        f"Resultados por Dimensiones de Inteligencia Emocional:\n"
        f"1. Atención Emocional: {atencion_score}/40 pts\n"
        f"   Dictamen: {atn_desc}\n\n"
        f"2. Claridad Emocional: {claridad_score}/40 pts\n"
        f"   Dictamen: {cla_desc}\n\n"
        f"3. Reparación Emocional: {reparacion_score}/40 pts\n"
        f"   Dictamen: {rep_desc}\n\n"
        f"Conclusión Clínica: " + (
            "Se observa un patrón armónico de autoconocimiento, comprensión de estados internos y habilidad para modular el afecto disfórico."
            if alertas_count == 0 else "Se recomienda orientar la intervención hacia el entrenamiento en habilidades de comprensión emocional o técnicas de desactivación rumiativa / reparación del estado de ánimo."
        )
    )
    return float(total_score), subscales_dict, classification, interpretation


# =========================================================================
# 13. DERS-E (ESCALA DE DIFICULTADES EN LA REGULACIÓN EMOCIONAL - HERVÁS & JÓDAR)
# =========================================================================
def process_ders_scoring(answers, patient_info=None):
    """
    DERS-E (Escala de Dificultades en la Regulación Emocional - Versión adaptada de 28 ítems por Hervás & Jódar, 2008)
    28 ítems con escala Likert de 5 puntos (1 a 5).
    5 Factores:
    - Descontrol Emocional (9 ítems): 3, 13, 14, 15, 17, 22, 25, 26, 28 (Media 16.2, DE 7.1).
    - Rechazo Emocional (7 ítems): 10, 11, 18, 19, 20, 23, 24 (Media 14.7, DE 6.4).
    - Interferencia Cotidiana (4 ítems): 12, 16, 21, 27 (Media 10.1, DE 3.8).
    - Desatención Emocional (4 ítems, inversos): 2, 6, 7, 9 (Media 9.6, DE 3.3).
    - Confusión Emocional (4 ítems, ítem 1 inverso): 1, 4, 5, 8 (Media 7.8, DE 3.1).
    Total: Rango 28 a 140 (Media 58.4, DE 17.6).
    """
    ans_map = _extract_answer_map(answers)
    reverse_items = {1, 2, 6, 7, 9}
    
    scored_items = {}
    for i in range(1, 29):
        v = ans_map.get(i, 3)
        if v < 1: v = 1
        if v > 5: v = 5
        scored_items[i] = (6 - v) if i in reverse_items else v
        
    descontrol_items = [3, 13, 14, 15, 17, 22, 25, 26, 28]
    rechazo_items = [10, 11, 18, 19, 20, 23, 24]
    interferencia_items = [12, 16, 21, 27]
    desatencion_items = [2, 6, 7, 9]
    confusion_items = [1, 4, 5, 8]
    
    descontrol_score = sum(scored_items[i] for i in descontrol_items)
    rechazo_score = sum(scored_items[i] for i in rechazo_items)
    interferencia_score = sum(scored_items[i] for i in interferencia_items)
    desatencion_score = sum(scored_items[i] for i in desatencion_items)
    confusion_score = sum(scored_items[i] for i in confusion_items)
    total_score = descontrol_score + rechazo_score + interferencia_score + desatencion_score + confusion_score
    
    if total_score < 58:
        classification = "Dificultades Bajas / Regulación Emocional Óptima"
        alerta = "normal"
        desc_global = "Puntuación en el percentil inferior a la media normativa. La persona cuenta con recursos psicológicos sólidos para tolerar, comprender y modular sus experiencias emocionales sin verse desbordada."
    elif total_score <= 75:
        classification = "Dificultades Moderadas / Promedio Normativo"
        alerta = "leve"
        desc_global = "Puntuación dentro del rango medio esperado de la población. Manifiesta oscilaciones o dificultades ocasionales en la regulación del afecto displacentero, pero sin compromiso funcional severo."
    elif total_score <= 93:
        classification = "Dificultades Altas en Regulación Emocional (Significación Clínica)"
        alerta = "moderado"
        desc_global = "Puntuación superior a 1 desviación estándar sobre la media. Evidencia dificultades clínicamente significativas para contener impulsos, aceptar emociones desagradables o sostener actividades cotidianas durante episodios de malestar."
    else:
        classification = "Desregulación Emocional Severa (Alerta Clínica Alta)"
        alerta = "severo"
        desc_global = "Puntuación superior a 2 desviaciones estándar sobre la media. Indica dificultades generalizadas y graves en todos los componentes de la regulación afectiva, con alto riesgo de conductas impulsivas o desbordamiento emocional desadaptativo."

    subscales_dict = {
        "Descontrol Emocional": {
            "pd": f"{descontrol_score} / 45",
            "nivel": "Elevado" if descontrol_score >= 23 else ("Moderado" if descontrol_score >= 17 else "Bajo"),
            "alerta": "severo" if descontrol_score >= 23 else ("moderado" if descontrol_score >= 17 else "normal"),
            "criterio": "Norma Hervás: M=16.2, DE=7.1"
        },
        "Rechazo Emocional": {
            "pd": f"{rechazo_score} / 35",
            "nivel": "Elevado" if rechazo_score >= 21 else ("Moderado" if rechazo_score >= 15 else "Bajo"),
            "alerta": "severo" if rechazo_score >= 21 else ("moderado" if rechazo_score >= 15 else "normal"),
            "criterio": "Norma Hervás: M=14.7, DE=6.4"
        },
        "Interferencia Cotidiana": {
            "pd": f"{interferencia_score} / 20",
            "nivel": "Elevado" if interferencia_score >= 14 else ("Moderado" if interferencia_score >= 11 else "Bajo"),
            "alerta": "severo" if interferencia_score >= 14 else ("moderado" if interferencia_score >= 11 else "normal"),
            "criterio": "Norma Hervás: M=10.1, DE=3.8"
        },
        "Desatención Emocional": {
            "pd": f"{desatencion_score} / 20",
            "nivel": "Elevado" if desatencion_score >= 13 else ("Moderado" if desatencion_score >= 10 else "Bajo"),
            "alerta": "severo" if desatencion_score >= 13 else ("moderado" if desatencion_score >= 10 else "normal"),
            "criterio": "Norma Hervás: M=9.6, DE=3.3"
        },
        "Confusión Emocional": {
            "pd": f"{confusion_score} / 20",
            "nivel": "Elevado" if confusion_score >= 11 else ("Moderado" if confusion_score >= 8 else "Bajo"),
            "alerta": "severo" if confusion_score >= 11 else ("moderado" if confusion_score >= 8 else "normal"),
            "criterio": "Norma Hervás: M=7.8, DE=3.1"
        },
        "Puntuación Global DERS-E": {
            "pd": f"{total_score} / 140",
            "nivel": classification,
            "alerta": alerta,
            "criterio": "Baremo Hervás & Jódar (M=58.4, DE=17.6)"
        }
    }

    interpretation = (
        f"INFORME PSICOMÉTRICO: ESCALA DE DIFICULTADES EN LA REGULACIÓN EMOCIONAL (DERS-E)\n\n"
        f"• Puntuación Total Global: {total_score}/140 pts\n"
        f"• Clasificación Clínica: {classification}\n"
        f"• Referencia Baremo: Adaptación española de 28 ítems (Hervás & Jódar, 2008; N=254)\n\n"
        f"Interpretación Diagnóstica:\n{desc_global}\n\n"
        f"Perfil Dimensional por Factores:\n"
        f"1. Descontrol Emocional: {descontrol_score}/45 pts (M=16.2, DE=7.1) — Nivel {subscales_dict['Descontrol Emocional']['nivel']}.\n"
        f"2. Rechazo Emocional: {rechazo_score}/35 pts (M=14.7, DE=6.4) — Nivel {subscales_dict['Rechazo Emocional']['nivel']}.\n"
        f"3. Interferencia Cotidiana: {interferencia_score}/20 pts (M=10.1, DE=3.8) — Nivel {subscales_dict['Interferencia Cotidiana']['nivel']}.\n"
        f"4. Desatención Emocional: {desatencion_score}/20 pts (M=9.6, DE=3.3) — Nivel {subscales_dict['Desatención Emocional']['nivel']}.\n"
        f"5. Confusión Emocional: {confusion_score}/20 pts (M=7.8, DE=3.1) — Nivel {subscales_dict['Confusión Emocional']['nivel']}.\n\n"
        f"Recomendaciones Clínicas: " + (
            "Se recomienda focalizar el plan terapéutico en técnicas de aceptación emocional (reducción de culpa y vergüenza secundaria), entrenamiento en tolerancia al malestar y habilidades DBT de regulación del afecto e impulsividad."
            if total_score >= 76 else "El paciente conserva un repertorio funcional de regulación afectiva adecuado para las demandas de su vida diaria."
        )
    )
    return float(total_score), subscales_dict, classification, interpretation
# =========================================================================
# 36. CAST (Cannabis Abuse Screening Test)
# =========================================================================
def process_cast_scoring(answers):
    """
    CAST - Cannabis Abuse Screening Test (Legleye et al., 2007)
    6 ítems con escala Likert de 5 puntos (0=Nunca, 1=Raramente, 2=De vez en cuando, 3=Bastante a menudo, 4=Muy a menudo).
    
    Baremos validados (EMCDDA / OEDA / DEVIDA):
    1. Puntuación Aditiva Continua (0 a 24 puntos):
       - 0 a 2 pts: Consumo No Problemático (Bajo Riesgo)
       - 3 a 6 pts: Consumo Problemático Moderado
       - 7 a 24 pts: Consumo Problemático de Alto Riesgo / Posible Dependencia
    2. Puntuación Dicotomizada Oficial (0 a 6 puntos):
       - Ítems 1 y 2: umbral >= 2 (1 punto)
       - Ítems 3, 4, 5, 6: umbral >= 1 (1 punto)
       - 0 a 1 pt: No problemático
       - 2 a 3 pts: Problemático bajo/medio riesgo
       - 4 a 6 pts: Problemático alto riesgo (alta sensibilidad para abuso/dependencia DSM)
    """
    ans_map = _extract_answer_map(answers)
    
    # Puntuación aditiva (0-24)
    item_scores = [ans_map.get(i, 0) for i in range(1, 7)]
    total_score = sum(item_scores)
    
    # Puntuación dicotomizada (0-6)
    dichot_items = {}
    dichot_items[1] = 1 if ans_map.get(1, 0) >= 2 else 0
    dichot_items[2] = 1 if ans_map.get(2, 0) >= 2 else 0
    dichot_items[3] = 1 if ans_map.get(3, 0) >= 1 else 0
    dichot_items[4] = 1 if ans_map.get(4, 0) >= 1 else 0
    dichot_items[5] = 1 if ans_map.get(5, 0) >= 1 else 0
    dichot_items[6] = 1 if ans_map.get(6, 0) >= 1 else 0
    dichot_score = sum(dichot_items.values())
    
    # Subdimensiones clínicas
    solitario_score = ans_map.get(1, 0) + ans_map.get(2, 0)
    control_score = ans_map.get(3, 0) + ans_map.get(5, 0)
    social_score = ans_map.get(4, 0) + ans_map.get(6, 0)
    
    # Clasificación clínica según baremo dual
    if total_score <= 2 and dichot_score <= 1:
        classification = "Consumo No Problemático (Bajo Riesgo)"
        alerta = "normal"
        desc_global = "El patrón de consumo de cannabis no presenta signos de interferencia, compulsión ni consecuencias negativas relevantes en las actividades cotidianas."
    elif total_score <= 6 and dichot_score <= 3:
        classification = "Consumo Problemático Moderado"
        alerta = "moderado"
        desc_global = "Se evidencian signos incipientes de uso problemático de cannabis. El consumo ha comenzado a interferir ocasionalmente en la memoria, el estado de ánimo o las relaciones interpersonales."
    else:
        classification = "Consumo Problemático de Alto Riesgo"
        alerta = "severo"
        desc_global = "El paciente presenta un patrón de consumo de alto riesgo con alta probabilidad de dependencia o abuso clínico (criterios DSM-5 / CIE-11). Se observan dificultades de control, consecuencias psicosociales o consumo en solitario/matutino consolidado."
        
    subscales_dict = {
        "Puntuación Aditiva Directa": {
            "pd": f"{total_score} / 24",
            "nivel": classification,
            "alerta": alerta,
            "criterio": "Rango 0-2 (Bajo riesgo), 3-6 (Moderado), 7-24 (Alto riesgo)"
        },
        "Puntuación Dicotomizada (EMCDDA / OEDA)": {
            "pd": f"{dichot_score} / 6",
            "nivel": "Alto Riesgo" if dichot_score >= 4 else ("Riesgo Moderado" if dichot_score >= 2 else "No Problemático"),
            "alerta": "severo" if dichot_score >= 4 else ("moderado" if dichot_score >= 2 else "normal"),
            "criterio": "Umbral Oficial: 0-1 (No prob.), 2-3 (Bajo riesgo), 4-6 (Alto riesgo)"
        },
        "Consumo Matutino y en Solitario": {
            "pd": f"{solitario_score} / 8",
            "nivel": "Elevado" if solitario_score >= 5 else ("Moderado" if solitario_score >= 2 else "Bajo"),
            "alerta": "severo" if solitario_score >= 5 else ("moderado" if solitario_score >= 2 else "normal"),
            "criterio": "Ítems 1 y 2 (Consumo antes del mediodía y en soledad)"
        },
        "Problemas Cognitivos e Intentos Fallidos": {
            "pd": f"{control_score} / 8",
            "nivel": "Elevado" if control_score >= 5 else ("Moderado" if control_score >= 2 else "Bajo"),
            "alerta": "severo" if control_score >= 5 else ("moderado" if control_score >= 2 else "normal"),
            "criterio": "Ítems 3 y 5 (Fallas de memoria e intentos infructuosos de reducir)"
        },
        "Consecuencias Negativas y Quejas Familiares": {
            "pd": f"{social_score} / 8",
            "nivel": "Elevado" if social_score >= 5 else ("Moderado" if social_score >= 2 else "Bajo"),
            "alerta": "severo" if social_score >= 5 else ("moderado" if social_score >= 2 else "normal"),
            "criterio": "Ítems 4 y 6 (Advertencias familiares y problemas/conflictos)"
        }
    }
    
    interpretation = (
        f"INFORME PSICOMÉTRICO: ESCALA DE DESPISTAJE DE CONSUMO PROBLEMÁTICO DE CANNABIS (CAST)\n\n"
        f"• Puntuación Directa Aditiva: {total_score}/24 pts\n"
        f"• Puntuación Dicotomizada (EMCDDA): {dichot_score}/6 criterios positivos\n"
        f"• Clasificación Clínica: {classification}\n\n"
        f"Interpretación Diagnóstica:\n{desc_global}\n\n"
        f"Análisis Dimensional:\n"
        f"1. Consumo Matutino y en Soledad: {solitario_score}/8 pts — Nivel {subscales_dict['Consumo Matutino y en Solitario']['nivel']}.\n"
        f"2. Pérdida de Control y Fallas de Memoria: {control_score}/8 pts — Nivel {subscales_dict['Problemas Cognitivos e Intentos Fallidos']['nivel']}.\n"
        f"3. Repercusión Social y Conflictos: {social_score}/8 pts — Nivel {subscales_dict['Consecuencias Negativas y Quejas Familiares']['nivel']}.\n\n"
        f"Pautas de Intervención Recomendadas: " + (
            "Se aconseja intervención psicoterapéutica formal basada en TCC y prevención de recaídas, trabajo en estresores desencadenantes del consumo en solitario y evaluación médica/psiquiátrica integral."
            if (total_score >= 7 or dichot_score >= 4) else (
                "Se sugiere intervención breve motivacional (modelo de Miller & Rollnick), clarificación de valores, establecimiento de metas de reducción de daños y psicoeducación sobre riesgos cognitivos."
                if (total_score >= 3 or dichot_score >= 2) else
                "Reforzar pautas de autocuidado, estilos de vida saludables y psicoeducación preventiva."
            )
        )
    )
    return float(total_score), subscales_dict, classification, interpretation


# =========================================================================
# 37. CUDIT-R (Cannabis Use Disorders Identification Test - Revised)
# =========================================================================
def process_cudit_r_scoring(answers):
    """
    CUDIT-R - Cannabis Use Disorders Identification Test - Revised (Adamson et al., 2010)
    8 ítems (Ítems 1-7: escala 0-4; Ítem 8: 0, 2 o 4).
    Rango total: 0 a 32 puntos.
    
    Puntos de corte oficiales (DSM-5 / CIE-11):
    - 0 a 7 pts: Consumo de Bajo Riesgo / No Problemático
    - 8 a 11 pts: Consumo de Riesgo / Uso Peligroso (Hazardous Use)
    - 12 a 32 pts: Probable Trastorno por Consumo de Cannabis (TCC)
      (Sensibilidad > 91% en punto de corte >= 13 para dependencia)
    """
    ans_map = _extract_answer_map(answers)
    
    total_score = sum(ans_map.get(i, 0) for i in range(1, 9))
    
    # Subdimensiones
    patron_score = ans_map.get(1, 0) + ans_map.get(2, 0)
    dependencia_score = ans_map.get(3, 0) + ans_map.get(5, 0) + ans_map.get(8, 0)
    psicosocial_score = ans_map.get(4, 0) + ans_map.get(6, 0)
    riesgo_fisico_score = ans_map.get(7, 0)
    
    if total_score <= 7:
        classification = "Consumo de Bajo Riesgo / No Problemático"
        alerta = "normal"
        desc_global = "El patrón de consumo de los últimos 6 meses se encuentra dentro de niveles no peligrosos, sin signos de dependencia psicológica o fisiológica ni deterioro funcional sustancial."
    elif total_score <= 11:
        classification = "Consumo de Riesgo / Uso Peligroso (Hazardous Use)"
        alerta = "moderado"
        desc_global = "El paciente presenta un nivel de consumo que incrementa significativamente el riesgo de consecuencias adversas para la salud física, mental y el funcionamiento ocupacional o social."
    else:
        classification = "Probable Trastorno por Consumo de Cannabis (TCC)"
        alerta = "severo"
        desc_global = "Puntuación en rango clínico altamente sugestiva de Trastorno por Consumo de Cannabis (DSM-5 / CIE-11). Se observan signos de dependencia, compulsión por la sustancia y persistencia del uso a pesar de consecuencias negativas evidentes."

    subscales_dict = {
        "Puntuación Global CUDIT-R": {
            "pd": f"{total_score} / 32",
            "nivel": classification,
            "alerta": alerta,
            "criterio": "Corte Clínico: 0-7 (Bajo riesgo), 8-11 (Riesgo/Peligroso), 12-32 (Probable TCC)"
        },
        "Frecuencia e Intensidad de Intoxicación": {
            "pd": f"{patron_score} / 8",
            "nivel": "Elevado" if patron_score >= 5 else ("Moderado" if patron_score >= 3 else "Bajo"),
            "alerta": "severo" if patron_score >= 5 else ("moderado" if patron_score >= 3 else "normal"),
            "criterio": "Ítems 1 y 2 (Frecuencia semanal y horas bajo efecto al día)"
        },
        "Dependencia y Pérdida de Control": {
            "pd": f"{dependencia_score} / 12",
            "nivel": "Elevado" if dependencia_score >= 7 else ("Moderado" if dependencia_score >= 4 else "Bajo"),
            "alerta": "severo" if dependencia_score >= 7 else ("moderado" if dependencia_score >= 4 else "normal"),
            "criterio": "Ítems 3, 5 y 8 (Incapacidad de frenar, tiempo invertido e intentos de cese)"
        },
        "Consecuencias Negativas y Afectación Cognitiva": {
            "pd": f"{psicosocial_score} / 8",
            "nivel": "Elevado" if psicosocial_score >= 5 else ("Moderado" if psicosocial_score >= 3 else "Bajo"),
            "alerta": "severo" if psicosocial_score >= 5 else ("moderado" if psicosocial_score >= 3 else "normal"),
            "criterio": "Ítems 4 y 6 (Incumplimiento de obligaciones y fallas de memoria)"
        },
        "Consumo en Situaciones de Riesgo Físico": {
            "pd": f"{riesgo_fisico_score} / 4",
            "nivel": "Elevado" if riesgo_fisico_score >= 3 else ("Moderado" if riesgo_fisico_score >= 1 else "Nulo"),
            "alerta": "severo" if riesgo_fisico_score >= 3 else ("moderado" if riesgo_fisico_score >= 1 else "normal"),
            "criterio": "Ítem 7 (Conducir o realizar actividades peligrosas bajo intoxicación)"
        }
    }
    
    interpretation = (
        f"INFORME PSICOMÉTRICO: TEST DE IDENTIFICACIÓN DE TRASTORNOS POR CONSUMO DE CANNABIS (CUDIT-R)\n\n"
        f"• Puntuación Total Global: {total_score}/32 pts\n"
        f"• Clasificación Diagnóstica: {classification}\n"
        f"• Sensibilidad / Especificidad: 91% / 90% para TCC (DSM-5 / CIE-11)\n\n"
        f"Interpretación Clínica:\n{desc_global}\n\n"
        f"Perfil Dimensional:\n"
        f"1. Frecuencia e Intensidad: {patron_score}/8 pts — Nivel {subscales_dict['Frecuencia e Intensidad de Intoxicación']['nivel']}.\n"
        f"2. Dependencia y Pérdida de Control: {dependencia_score}/12 pts — Nivel {subscales_dict['Dependencia y Pérdida de Control']['nivel']}.\n"
        f"3. Consecuencias Negativas y Memoria: {psicosocial_score}/8 pts — Nivel {subscales_dict['Consecuencias Negativas y Afectación Cognitiva']['nivel']}.\n"
        f"4. Riesgo Físico / Peligrosidad: {riesgo_fisico_score}/4 pts — Nivel {subscales_dict['Consumo en Situaciones de Riesgo Físico']['nivel']}.\n\n"
        f"Plan Terapéutico e Indicaciones: " + (
            "Se requiere evaluación clínica estructurada para Trastorno por Consumo de Cannabis. Se recomienda iniciar protocolo TCC enfocado en manejo de contingencias, reestructuración cognitiva de creencias sobre la sustancia, desarrollo de repertorios alternativos de gratificación y psicoeducación familiar."
            if total_score >= 12 else (
                "Se recomienda intervención breve motivacional (FRAMES), exploración de ambivalencia, establecimiento de límites claros de consumo o periodo de abstinencia de prueba, y monitoreo psicométrico a 3 meses."
                if total_score >= 8 else
                "El perfil actual no denota consumo problemático. Mantener psicoeducación preventiva y pautas de autocuidado general."
            )
        )
    )
    return float(total_score), subscales_dict, classification, interpretation


# =========================================================================
# TEST DE MATRICES PROGRESIVAS DE RAVEN (ESCALA GENERAL - SPM, 60 ÍTEMS)
# =========================================================================
RAVEN_SPM_ANSWER_KEY = {
    # Serie A (1-12)
    'A1': 4, 'A2': 5, 'A3': 1, 'A4': 2, 'A5': 6, 'A6': 3,
    'A7': 6, 'A8': 2, 'A9': 1, 'A10': 3, 'A11': 4, 'A12': 5,
    # Serie B (13-24)
    'B1': 2, 'B2': 6, 'B3': 1, 'B4': 2, 'B5': 1, 'B6': 3,
    'B7': 5, 'B8': 6, 'B9': 4, 'B10': 3, 'B11': 4, 'B12': 5,
    # Serie C (25-36)
    'C1': 8, 'C2': 2, 'C3': 3, 'C4': 8, 'C5': 7, 'C6': 4,
    'C7': 5, 'C8': 1, 'C9': 7, 'C10': 6, 'C11': 1, 'C12': 2,
    # Serie D (37-48)
    'D1': 3, 'D2': 4, 'D3': 3, 'D4': 7, 'D5': 8, 'D6': 6,
    'D7': 5, 'D8': 4, 'D9': 1, 'D10': 2, 'D11': 5, 'D12': 6,
    # Serie E (49-60)
    'E1': 7, 'E2': 6, 'E3': 8, 'E4': 2, 'E5': 1, 'E6': 5,
    'E7': 1, 'E8': 6, 'E9': 3, 'E10': 2, 'E11': 4, 'E12': 5,
}

# Composición esperada aproximada por serie (A, B, C, D, E) según Puntaje Directo total (Raven SPM)
_RAVEN_EXPECTED_TABLE = [
    (15, (7, 4, 2, 1, 1)),
    (20, (8, 5, 3, 3, 1)),
    (25, (9, 6, 5, 4, 1)),
    (30, (10, 7, 6, 5, 2)),
    (35, (10, 8, 7, 7, 3)),
    (40, (11, 9, 8, 8, 4)),
    (45, (11, 10, 9, 9, 6)),
    (50, (12, 11, 10, 10, 7)),
    (55, (12, 12, 11, 11, 9)),
    (60, (12, 12, 12, 12, 12)),
]


def _get_raven_expected_series(total_pd):
    closest = min(_RAVEN_EXPECTED_TABLE, key=lambda row: abs(row[0] - total_pd))
    return closest[1]


def process_raven_scoring(answers, patient_info=None):
    """
    Corrige el Test de Matrices Progresivas de Raven (Escala General - 60 ítems, Series A-E).
    Compara cada respuesta contra la clave oficial de respuestas correctas (1 pt por acierto, máx. 60).
    """
    ans_map = {}
    if isinstance(answers, dict):
        for k, v in answers.items():
            ans_map[str(k).strip().upper()] = v

    series_scores = {'A': 0, 'B': 0, 'C': 0, 'D': 0, 'E': 0}
    total_correct = 0
    answered_count = 0

    series_list = ['A', 'B', 'C', 'D', 'E']
    idx = 0
    for s_letter in series_list:
        for num_in_series in range(1, 13):
            idx += 1
            mat_code = f"{s_letter}{num_in_series}"
            correct_opt = RAVEN_SPM_ANSWER_KEY[mat_code]
            raw_val = ans_map.get(mat_code)
            if raw_val is None:
                raw_val = ans_map.get(str(idx))
            if raw_val is not None and str(raw_val).strip() != '':
                answered_count += 1
                try:
                    if int(float(str(raw_val).strip())) == correct_opt:
                        series_scores[s_letter] += 1
                        total_correct += 1
                except (TypeError, ValueError):
                    pass

    # Consistencia / Discrepancia por serie
    exp_a, exp_b, exp_c, exp_d, exp_e = _get_raven_expected_series(total_correct)
    exp_map = {'A': exp_a, 'B': exp_b, 'C': exp_c, 'D': exp_d, 'E': exp_e}
    discrepancies = {s: series_scores[s] - exp_map[s] for s in series_list}
    max_abs_disc = max(abs(v) for v in discrepancies.values()) if discrepancies else 0
    if max_abs_disc <= 2:
        consistencia_str = "Consistente (Protocolo válido; discrepancias ≤ ±2 por serie)"
    elif max_abs_disc == 3:
        consistencia_str = "Discrepancia leve (±3 en alguna serie; interpretar con cautela)"
    else:
        consistencia_str = f"Inconsistente (discrepancia máxima ±{max_abs_disc}; considerar fatiga, impulsividad o respuestas al azar)"

    # Baremo general de percentiles y Rango Intelectual (Raven SPM - población general jóvenes/adultos)
    if total_correct >= 56:
        percentil = "≥ 95"
        rango = "Rango I — Intelectualmente Superior"
    elif total_correct >= 53:
        percentil = "90"
        rango = "Rango II+ — Superior al Término Medio"
    elif total_correct >= 48:
        percentil = "75"
        rango = "Rango II — Superior al Término Medio"
    elif total_correct >= 44:
        percentil = "50–74"
        rango = "Rango III+ — Término Medio"
    elif total_correct >= 40:
        percentil = "50"
        rango = "Rango III — Término Medio"
    elif total_correct >= 35:
        percentil = "25–49"
        rango = "Rango III- — Término Medio (Límite Inferior)"
    elif total_correct >= 28:
        percentil = "10–24"
        rango = "Rango IV — Inferior al Término Medio"
    else:
        percentil = "≤ 5"
        rango = "Rango V — Deficiente"

    disc_summary = " | ".join(f"{s}: {discrepancies[s]:+d}" for s in series_list)

    subscales_dict = {
        "Puntuación Directa (Aciertos / 60)": total_correct,
        "Percentil Estimado (Baremo General)": percentil,
        "Serie A (Aciertos / 12)": series_scores['A'],
        "Serie B (Aciertos / 12)": series_scores['B'],
        "Serie C (Aciertos / 12)": series_scores['C'],
        "Serie D (Aciertos / 12)": series_scores['D'],
        "Serie E (Aciertos / 12)": series_scores['E'],
        "Consistencia del Protocolo": consistencia_str,
    }

    interpretation = (
        f"RESULTADO TEST DE MATRICES PROGRESIVAS DE RAVEN (ESCALA GENERAL - SPM)\n"
        f"• Puntuación Directa (PD): {total_correct} / 60 aciertos ({answered_count} ítems respondidos).\n"
        f"• Percentil Estimado (Baremo General Adultos/Jóvenes): Percentil {percentil}.\n"
        f"• Diagnóstico / Rango Intelectual: {rango}.\n\n"
        f"DESGLOSE POR SERIES:\n"
        f"• Serie A: {series_scores['A']}/12 | Serie B: {series_scores['B']}/12 | Serie C: {series_scores['C']}/12 | "
        f"Serie D: {series_scores['D']}/12 | Serie E: {series_scores['E']}/12.\n"
        f"• Discrepancias vs. composición esperada: {disc_summary}.\n"
        f"• Validez / Consistencia: {consistencia_str}.\n\n"
        f"Nota clínica: La Escala General de Raven evalúa capacidad eductiva y razonamiento analógico no verbal (factor g). "
        f"Interpretar siempre junto con la edad exacta del consultante, escolaridad, tiempo de ejecución y observación clínica."
    )

    return float(total_correct), subscales_dict, rango, interpretation


# =========================================================================
def calculate_test_scoring(test_code, answers, patient_info=None, db=None):
    """
    Dispatcher maestro para calcular el baremo psicométrico oficial de cualquier test.
    Retorna: (total_score, subscales_dict, classification, interpretation)
    """
    code = (test_code or '').strip().upper()
    patient_info = patient_info or {}

    # 0. RAVEN (Matrices Progresivas - Escala General, 60 ítems)
    if code in ('RAVEN', 'RAVEN-SPM', 'RAVEN-GENERAL', 'MATRICES-RAVEN') or 'RAVEN' in code:
        return process_raven_scoring(answers, patient_info=patient_info)

    # 1.1 ASRS v1.1 Informantes / Familiares (TDAH Adultos)
    if code in ('ASRS-INF', 'ASRS_INF', 'ASRS-ADHD-INF', 'ASRS-INFORMANTES', 'ASRS-FAMILIARES', 'ASRS-OBSERVADOR') or ('ASRS' in code and ('INF' in code or 'FAM' in code or 'OBS' in code)):
        return process_asrs_inf_scoring(answers)

    # 1.2 BAARS-IV Informantes (Barkley Adult ADHD Rating Scale)
    elif code in ('BAARS-IV-INF', 'BAARS_IV_INF', 'BAARS-INF', 'BAARS_INF', 'BAARS-IV', 'BARKLEY-INF', 'BARKLEY-TDAH-INF', 'BAARS') or 'BAARS' in code:
        return process_baars_inf_scoring(answers)

    # 1.3 WURS Retrospectivo para Padres (Wender Utah Rating Scale - 25 ítems)
    elif code in ('WURS-PADRES', 'WURS_PADRES', 'WURS-INF', 'WURS_INF', 'WURS-25', 'WURS') or 'WURS' in code:
        return process_wurs_scoring(answers)

    # 1. ASRS-ADHD (Autoinforme Adultos)
    elif code in ('ASRS-ADHD', 'TDAH', 'ADHD', 'ASRS') or 'ADHD' in code or 'TDAH' in code:
        return process_asrs_adhd_scoring(answers)
        
    # 2. BDI-II
    elif code in ('BDI-II', 'BDI2', 'BDI') or 'BDI' in code:
        return process_bdi2_scoring(answers)
        
    # 3. BAI
    elif code in ('BAI', 'BAI-BECK') or code == 'BAI':
        return process_bai_scoring(answers)
        
    # LSAS
    elif code in ('LSAS', 'LSAS-SR'):
        return process_lsas_scoring(answers)
        
    # SPIN
    elif code == 'SPIN':
        return process_spin_scoring(answers)
        
    # 4. AQ
    elif code in ('AQ', 'AQ-50', 'COCIENTE-AUTISTA'):
        return process_aq_scoring(answers)
        
    # 4.1 AQ RETROSPECTIVO INFORMANTES (AQ INVERSO)
    elif code in ('AQ-RETRO', 'AQ_RETRO', 'AQ-INFORMANTES', 'AQ-PADRES', 'AQ-INVERSO', 'AQ_INVERSO', 'AQ-RETROSPECTIVO'):
        return process_aq_retro_scoring(answers)
        
    # 5. CAT-Q
    elif code in ('CAT-Q', 'CATQ'):
        return process_catq_scoring(answers)
        
    # 6. TCS
    elif code in ('TCS', 'CONGRUENCIA-TRANS'):
        return process_tcs_scoring(answers)
        
    # 7. UGDS-GS
    elif code in ('UGDS-GS', 'UGDS', 'UTRECHT'):
        return process_ugds_scoring(answers)
        
    # 8. RAADS-R
    elif code in ('RAADS-R', 'RAADS'):
        return process_raads_scoring(answers)
        
    # 9. HOLLAND
    elif code in ('HOLLAND', 'RIASEC'):
        return process_holland_scoring(answers, db=db)
        
    # 10. MMPI-2
    elif code in ('MMPI-2', 'MMPI2', 'MMPI'):
        from mmpi2_scoring import process_mmpi2_scoring
        return process_mmpi2_scoring(answers, patient_info=patient_info)
        
    # 11. MCMI-II
    elif code in ('MCMI-II', 'MCMI2', 'MCMI', 'MILLON', 'MILLON-II'):
        from mcmi2_scoring import process_mcmi2_scoring
        return process_mcmi2_scoring(answers, patient_info=patient_info)
        
    # 12. BARSIT
    elif code == 'BARSIT':
        from barsit_test_data import process_barsit_scoring
        return process_barsit_scoring(answers, patient_info=patient_info)
        
    # 13. ZUNG-SDS
    elif code in ('ZUNG-SDS', 'ZUNG', 'SDS'):
        from routes_tests import process_zung_sds_scoring
        return process_zung_sds_scoring(answers)
        
    # 14. HAMILTON-D
    elif code in ('HAMILTON-D', 'HAM-D', 'HAMD'):
        from routes_tests import process_hamilton_d_scoring
        return process_hamilton_d_scoring(answers)
        
    # 15. IDARE-STAI
    elif code in ('IDARE-STAI', 'IDARE', 'STAI'):
        from routes_tests import process_idare_stai_scoring
        return process_idare_stai_scoring(answers)
        
    # 16. SCL-90-R
    elif code in ('SCL-90-R', 'SCL90', 'SCL-90'):
        from routes_tests import process_scl90r_scoring
        return process_scl90r_scoring(answers, patient_info=patient_info)
        
    # 17. BSI
    elif code in ('BSI', 'BSI-53'):
        from routes_tests import process_bsi_scoring
        return process_bsi_scoring(answers, patient_info=patient_info)
        
    # 18. BECK-BHS
    elif code in ('BECK-BHS', 'BHS'):
        from routes_tests import process_beck_bhs_scoring
        return process_beck_bhs_scoring(answers)
        
    # 19. SWLS
    elif code == 'SWLS':
        from routes_tests import process_swls_scoring
        return process_swls_scoring(answers)
        
    # 20. SHIM
    elif code in ('SHIM', 'IIEF-5'):
        from routes_tests import process_shim_scoring
        return process_shim_scoring(answers)
        
    # 21. NSSS-S
    elif code == 'NSSS-S':
        from routes_tests import process_nsss_s_scoring
        return process_nsss_s_scoring(answers)
        
    # 22. FSFI
    elif code == 'FSFI':
        from routes_tests import process_fsfi_scoring
        return process_fsfi_scoring(answers)
        
    # 23. MMSE
    elif code == 'MMSE':
        from routes_tests import process_mmse_scoring
        return process_mmse_scoring(answers)
        
    # 24. AtAS
    elif code == 'ATAS':
        from routes_tests import process_atas_scoring
        return process_atas_scoring(answers)
        
    # 25. CUVINO
    elif code == 'CUVINO':
        from routes_tests import process_cuvino_scoring
        return process_cuvino_scoring(answers)
        
    # 26. ABUSO-COERCITIVO
    elif code in ('ABUSO-COERCITIVO', 'EAPC'):
        from routes_tests import process_coercitivo_scoring
        return process_coercitivo_scoring(answers)
        
    # 27. VIOLENCIA-ECON
    elif code in ('VIOLENCIA-ECON', 'IVEP'):
        from routes_tests import process_econ_scoring
        return process_econ_scoring(answers)
        
    # 28. BPRS
    elif code == 'BPRS':
        from routes_tests import process_bprs_scoring
        return process_bprs_scoring(answers)
        
    # 29. PANSS-POS
    elif code in ('PANSS-POS', 'PANSS-P'):
        from routes_tests import process_panss_scoring
        return process_panss_scoring(answers)
        
    # 30. JUICIO-REALIDAD
    elif code in ('JUICIO-REALIDAD', 'IPRJC'):
        from routes_tests import process_juicio_scoring
        return process_juicio_scoring(answers)
        
    # 31. BSSC
    elif code == 'BSSC':
        from routes_tests import process_bssc_scoring
        return process_bssc_scoring(answers)
        
    # 32. TAS-20 (Alexitimia de Toronto)
    elif code in ('TAS-20', 'TAS20', 'ALEXITIMIA', 'TORONTO') or 'ALEXITIMIA' in code:
        return process_tas20_scoring(answers)
        
    # 33. ERQ (Cuestionario de Regulación Emocional)
    elif code in ('ERQ', 'REGULACION-EMOCIONAL', 'GROSS'):
        return process_erq_scoring(answers, patient_info=patient_info)
        
    # 34. TMMS-24 (Inteligencia Emocional Percibida)
    elif code in ('TMMS-24', 'TMMS24', 'TMMS', 'INTELIGENCIA-EMOCIONAL'):
        return process_tmms24_scoring(answers, patient_info=patient_info)
        
    # 35. DERS-E (Dificultades en la Regulación Emocional)
    elif code in ('DERS-E', 'DERS', 'DERS-28', 'DERS28'):
        return process_ders_scoring(answers, patient_info=patient_info)
        
    # 36. CAST (Cannabis Abuse Screening Test)
    elif code in ('CAST', 'CANNA-CAST', 'TEST-CAST') or 'CAST' in code:
        return process_cast_scoring(answers)
        
    # 37. CUDIT-R (Cannabis Use Disorders Identification Test - Revised)
    elif code in ('CUDIT-R', 'CUDITR', 'CUDIT', 'CUDIT-REVISED') or 'CUDIT' in code:
        return process_cudit_r_scoring(answers)
        
    # 38. HBI-19 (Inventario de Comportamiento Hipersexual)
    elif code in ('HBI-19', 'HBI', 'HBI19', 'HIPERSEXUALIDAD'):
        return process_hbi_scoring(answers)

    # 39. SAST (Test de Detección de Adicción Sexual - Patrick Carnes)
    elif code in ('SAST', 'SAST-25', 'SAST25', 'SAST-CARNES', 'ADICCION-SEXUAL'):
        return process_sast_scoring(answers)

    # 40. ADOS-2 Módulo 4 (Evaluación de TEA en Adultos con Fluidez Verbal)
    elif code in ('ADOS-2-M4', 'ADOS-M4', 'ADOS-2', 'ADOS2', 'ADOS'):
        return process_ados2_mod4_scoring(answers)

    # 41. BDDQ (Cribado Trastorno Dismórfico Corporal - Phillips)
    elif code in ('BDDQ', 'BDDQ-AS', 'BDDQ-DV', 'TDC-BDDQ'):
        return process_bddq_scoring(answers)

    # 42. DCQ (Dysmorphic Concern Questionnaire - Oosthuizen)
    elif code in ('DCQ', 'TDC-DCQ'):
        return process_dcq_scoring(answers)

    # 43. MDDI (Muscle Dysmorphic Disorder Inventory - Hildebrandt / Compte)
    elif code in ('MDDI', 'MDDI-13', 'DISMORFIA-MUSCULAR'):
        return process_mddi_scoring(answers)

    # 44. SCOFF (Cribado Breve de TCA - Morgan)
    elif code in ('SCOFF', 'TCA-SCOFF'):
        return process_scoff_scoring(answers)

    # 45. EAT-26 (Eating Attitudes Test-26 - Garner)
    elif code in ('EAT-26', 'EAT26', 'EAT'):
        return process_eat26_scoring(answers)

    # 46. BSQ (Body Shape Questionnaire - 34 ítems - Cooper)
    elif code in ('BSQ', 'BSQ-34', 'BSQ34'):
        return process_bsq_scoring(answers)

    # 47. EDE-Q (Eating Disorder Examination Questionnaire 6.0 - Fairburn)
    elif code in ('EDE-Q', 'EDEQ', 'EDE-Q-6', 'EDEQ-6'):
        return process_edeq_scoring(answers)

    # 48. SDI-2 (Sexual Desire Inventory - Spector et al. / Moyano & Sierra)
    elif code in ('SDI-2', 'SDI2', 'SDI', 'DESEO-SEXUAL'):
        return process_sdi2_scoring(answers, patient_info=patient_info)

    # 49. SAI-E (Sexual Arousability Inventory - Expanded - Hoon / Aluja et al.)
    elif code in ('SAI-E', 'SAIE', 'SAI'):
        return process_saie_scoring(answers)

    # 50. GRISS-M (Golombok Rust Inventory of Sexual Satisfaction - Mujer)
    elif code in ('GRISS-M', 'GRISSM', 'GRISS-MUJER', 'GRISS-F'):
        return process_griss_scoring(answers, version='M')

    # 51. GRISS-H (Golombok Rust Inventory of Sexual Satisfaction - Hombre)
    elif code in ('GRISS-H', 'GRISSH', 'GRISS-HOMBRE', 'GRISS'):
        return process_griss_scoring(answers, version='H')

    # 52. IIS (Inventario de Interacción Sexual - LoPiccolo & Steger)
    elif code in ('IIS', 'ISS-INTERACCION', 'INTERACCION-SEXUAL'):
        return process_iis_scoring(answers)

    # 53. WSID (Women's Sexual Interest Diagnostic Interview - DeRogatis)
    elif code in ('WSID', 'WSID-SF', 'HSDD-WSID'):
        return process_wsid_scoring(answers)

    # 54. PFSF (Profile of Female Sexual Function - McHorney / DeRogatis, 37 ítems)
    elif code in ('PFSF', 'PFSF-37'):
        return process_pfsf_scoring(answers)

    # 55. IIEF-15 (Índice Internacional de Función Eréctil Completo - Rosen et al., 1997)
    elif code in ('IIEF-15', 'IIEF15', 'IIEF'):
        return process_iief15_scoring(answers)

    # 56. CSFQ-14 (Cuestionario de Cambios en el Funcionamiento Sexual - Clayton et al., 1997)
    elif code in ('CSFQ-14', 'CSFQ14', 'CSFQ'):
        return process_csfq14_scoring(answers)

    # 57. SEAR (Self-Esteem And Relationship Questionnaire - Rejas-Gutiérrez et al., 2005)
    elif code in ('SEAR', 'SEAR-14'):
        return process_sear_scoring(answers)

    # Fallback genérico
    else:
        try:
            total_score = float(sum(int(float(v)) for v in answers.values() if str(v).replace('.', '', 1).isdigit()))
            classification = "Completado"
            interpretation = f"Puntuación Total Obtenida: {total_score} pts."
            subscales_dict = {"Puntuación Total": total_score}
        except Exception:
            total_score, subscales_dict, classification, interpretation = 0.0, {}, "Completado", "Respuestas registradas exitosamente."
        return total_score, subscales_dict, classification, interpretation



def process_lsas_scoring(answers):
    ans_map = _extract_answer_map(answers)
    total_miedo = 0
    total_evitacion = 0
    for i in range(1, 49):
        val = ans_map.get(i, 0)
        if i % 2 != 0:
            total_miedo += val
        else:
            total_evitacion += val
    total = total_miedo + total_evitacion
    
    if total <= 54: clas = "Ansiedad Social Leve o Inexistente"
    elif total <= 65: clas = "Ansiedad Social Moderada"
    elif total <= 80: clas = "Ansiedad Social Marcada"
    elif total <= 95: clas = "Ansiedad Social Severa"
    else: clas = "Ansiedad Social Muy Severa"
    
    interp = f"Miedo: {total_miedo}/72. Evitación: {total_evitacion}/72. El paciente presenta un cuadro compatible con {clas.lower()}."
    return total, {"Miedo": total_miedo, "Evitación": total_evitacion}, clas, interp

def process_spin_scoring(answers):
    ans_map = _extract_answer_map(answers)
    total = sum(ans_map.get(i, 0) for i in range(1, 18))
    
    if total <= 20: clas = "Sin Ansiedad Social Clínica"
    elif total <= 30: clas = "Ansiedad Social Leve"
    elif total <= 40: clas = "Ansiedad Social Moderada"
    elif total <= 50: clas = "Ansiedad Social Severa"
    else: clas = "Ansiedad Social Muy Severa"
    
    interp = f"Puntuación total: {total}/68. El paciente reporta síntomas compatibles con {clas.lower()}."
    return total, {"Puntuación Total": total}, clas, interp


# =========================================================================
# 38. HBI-19 (INVENTARIO DE COMPORTAMIENTO HIPERSEXUAL - REID ET AL.)
# =========================================================================
def process_hbi_scoring(answers):
    """
    HBI-19: Inventario de Comportamiento Hipersexual (Reid, Garos & Carpenter, 2011).
    19 reactivos con escala Likert de 1 a 5 (1=Nunca a 5=Muy a menudo). Rango total: 19 a 95 puntos.
    
    Subescalas Oficiales:
    - Control (8 ítems): 2, 4, 7, 10, 11, 12, 15, 17 (Rango: 8-40)
    - Afrontamiento / Coping (7 ítems): 1, 3, 6, 8, 13, 16, 18 (Rango: 7-35)
    - Consecuencias (4 ítems): 5, 9, 14, 19 (Rango: 4-20)
    
    Punto de corte clínico oficial: Total >= 53 pts.
    """
    ans_map = _extract_answer_map(answers)
    
    control_items = [2, 4, 7, 10, 11, 12, 15, 17]
    coping_items = [1, 3, 6, 8, 13, 16, 18]
    consequences_items = [5, 9, 14, 19]
    
    control_score = sum(ans_map.get(i, 1) for i in control_items)
    coping_score = sum(ans_map.get(i, 1) for i in coping_items)
    consequences_score = sum(ans_map.get(i, 1) for i in consequences_items)
    
    total_score = control_score + coping_score + consequences_score
    
    is_clinical = total_score >= 53
    if is_clinical:
        classification = "Conducta Hipersexual Clínicamente Significativa (Riesgo Alto de Trastorno por Conducta Sexual Compulsiva)"
        alerta_global = "severo"
        interp_resumen = f"Puntuación total obtenida: {total_score}/95 pts (>= 53, umbral clínico superado). Los resultados indican un patrón marcado de conducta sexual compulsiva/hipersexualidad caracterizado por descontrol en los impulsos eróticos, uso del sexo como estrategia desadaptativa de regulación emocional e interferencia negativa en el funcionamiento personal, laboral o social."
    else:
        classification = "Comportamiento Sexual No Clínico / Dentro de Límites Normativos"
        alerta_global = "normal"
        interp_resumen = f"Puntuación total obtenida: {total_score}/95 pts (< 53). Los resultados se ubican dentro del rango esperado para población general, sugiriendo un nivel adecuado de autocontrol sobre los impulsos sexuales y ausencia de interferencia severa en áreas vitales."
        
    subscales_dict = {
        "Control": {
            "nombre": "Falta de Control sobre la Conducta Sexual",
            "pd": control_score,
            "baremo": "Rango: 8-40 (Corte orientativo: >= 22)",
            "nivel": "Elevado / Descontrol Marcado" if control_score >= 22 else "Normal / Control Preservado",
            "criterio": "Dificultad recurrente para detener o regular impulsos sexuales a pesar de compromisos o valores personales.",
            "alerta": "severo" if control_score >= 22 else "normal"
        },
        "Afrontamiento": {
            "nombre": "Afrontamiento / Regulación Emocional Disfuncional",
            "pd": coping_score,
            "baremo": "Rango: 7-35 (Corte orientativo: >= 20)",
            "nivel": "Elevado / Regulación Disfuncional" if coping_score >= 20 else "Normal / Afrontamiento Adaptativo",
            "criterio": "Uso del sexo como vía de escape o alivio inmediato ante ansiedad, tristeza, soledad o estrés.",
            "alerta": "severo" if coping_score >= 20 else "normal"
        },
        "Consecuencias": {
            "nombre": "Consecuencias Negativas e Interferencia Vital",
            "pd": consequences_score,
            "baremo": "Rango: 4-20 (Corte orientativo: >= 11)",
            "nivel": "Elevado / Interferencia Significativa" if consequences_score >= 11 else "Normal / Sin Interferencia Marcada",
            "criterio": "Impacto adverso en el trabajo, estudios, metas vitales o responsabilidades cotidianas.",
            "alerta": "severo" if consequences_score >= 11 else "normal"
        }
    }
    
    return total_score, subscales_dict, classification, interp_resumen


# =========================================================================
# 39. SAST (TEST DE DETECCIÓN DE ADICCIÓN SEXUAL - PATRICK CARNES)
# =========================================================================
def process_sast_scoring(answers):
    """
    SAST: Test de Detección de Adicción Sexual (Patrick Carnes, 1983).
    25 reactivos dicotómicos (Sí=1, No=0). Rango total: 0 a 25 puntos.
    
    Punto de corte clínico estándar de Patrick Carnes:
    - 0 a 5 pts: Bajo Riesgo / Comportamiento No Adictivo.
    - 6 a 12 pts: Riesgo Moderado / Indicadores de Compulsividad.
    - 13 a 25 pts: Alto Riesgo / Adicción Sexual Probable (Punto de Corte Clínico Carnes >= 13).
    """
    ans_map = _extract_answer_map(answers)
    
    antec_items = [1, 2]
    preoc_items = [3, 18, 20, 25]
    control_items = [7, 10, 12, 15, 17, 24]
    consec_items = [4, 5, 6, 8, 9, 13, 14, 16, 21]
    secr_items = [11, 19, 22, 23]
    
    antec_score = sum(1 for i in antec_items if ans_map.get(i, 0) == 1)
    preoc_score = sum(1 for i in preoc_items if ans_map.get(i, 0) == 1)
    control_score = sum(1 for i in control_items if ans_map.get(i, 0) == 1)
    consec_score = sum(1 for i in consec_items if ans_map.get(i, 0) == 1)
    secr_score = sum(1 for i in secr_items if ans_map.get(i, 0) == 1)
    
    total_score = sum(1 for i in range(1, 26) if ans_map.get(i, 0) == 1)
    
    if total_score >= 13:
        classification = "Alto Riesgo / Compatible con Adicción Sexual o Compulsividad Severa (Punto de Corte de Carnes >= 13)"
        alerta_global = "severo"
        interp_resumen = f"Puntuación total obtenida: {total_score}/25 respuestas afirmativas (>= 13, umbral clínico de Carnes alcanzado). El perfil sugiere alta probabilidad de trastorno por adicción sexual / comportamiento sexual compulsivo. Se evidencian indicadores clínicos de descontrol de impulsos, rumiación sexual obsesiva, afecto depresivo o culpa poscoital y desatención de responsabilidades vitales."
    elif total_score >= 6:
        classification = "Riesgo Moderado / Indicadores Significativos de Compulsividad Sexual"
        alerta_global = "moderado"
        interp_resumen = f"Puntuación total obtenida: {total_score}/25 respuestas afirmativas. Se observan rasgos moderados de compulsividad sexual o preocupación erótica recurrente sin cumplir necesariamente el criterio completo de adicción grave. Se recomienda exploración clínica complementaria."
    else:
        classification = "Bajo Riesgo / Comportamiento Sexual No Adictivo"
        alerta_global = "normal"
        interp_resumen = f"Puntuación total obtenida: {total_score}/25 respuestas afirmativas (<= 5). No se identifican indicadores significativos de adicción al sexo ni pérdida de control desadaptativa en el funcionamiento personal."
        
    subscales_dict = {
        "Antecedentes": {
            "nombre": "Antecedentes y Vulnerabilidad Temprana",
            "pd": antec_score,
            "baremo": "Rango: 0-2",
            "nivel": "Presente" if antec_score > 0 else "Ausente",
            "criterio": "Historia de trauma o dinámicas familiares relacionadas con la sexualidad.",
            "alerta": "moderado" if antec_score > 0 else "normal"
        },
        "Preocupación": {
            "nombre": "Obsesión y Preocupación Sexual",
            "pd": preoc_score,
            "baremo": "Rango: 0-4 (Punto crítico: >= 2)",
            "nivel": "Elevado" if preoc_score >= 2 else "Normal",
            "criterio": "Pensamientos e impulsos sexuales recurrentes e invasivos.",
            "alerta": "severo" if preoc_score >= 2 else "normal"
        },
        "Control": {
            "nombre": "Pérdida de Control e Impulsividad",
            "pd": control_score,
            "baremo": "Rango: 0-6 (Punto crítico: >= 3)",
            "nivel": "Elevado / Descontrol" if control_score >= 3 else "Preservado",
            "criterio": "Fracaso reiterado para frenar conductas sexuales a pesar del deseo de parar.",
            "alerta": "severo" if control_score >= 3 else "normal"
        },
        "Consecuencias": {
            "nombre": "Consecuencias Negativas, Culpa y Depresión",
            "pd": consec_score,
            "baremo": "Rango: 0-9 (Punto crítico: >= 4)",
            "nivel": "Significativo / Culpa Marcada" if consec_score >= 4 else "Bajo / Sin Impacto",
            "criterio": "Afectación en relaciones, sentimientos de degradación, vacío poscoital o problemas legales.",
            "alerta": "severo" if consec_score >= 4 else "normal"
        },
        "Secretismo": {
            "nombre": "Secretismo, Evasión y Doble Vida",
            "pd": secr_score,
            "baremo": "Rango: 0-4 (Punto crítico: >= 2)",
            "nivel": "Elevado" if secr_score >= 2 else "Normal",
            "criterio": "Ocultamiento de conductas y uso del sexo para evadir problemas.",
            "alerta": "severo" if secr_score >= 2 else "normal"
        }
    }
    
    return total_score, subscales_dict, classification, interp_resumen


# =========================================================================
# 40. ADOS-2 MÓDULO 4 (PROTOCOLO DE ENTREVISTA Y OBSERVACIÓN CLÍNICA TEA ADULTOS)
# =========================================================================
def process_ados2_mod4_scoring(answers):
    """
    Algoritmo Diagnóstico ADOS-2 Módulo 4 (Adolescentes Tardíos y Adultos con Fluidez Verbal):
    12 ítems de codificación conductual estandarizada (0 a 3):
    - Dominio A: Afecto Social (AS) -> Ítems 1 a 8 (A1 a A8)
    - Dominio B: Conductas Restringidas y Repetitivas (CRR) -> Ítems 9 a 12 (B1 a B4)
    Regla algorítmica oficial ADOS-2:
    Las puntuaciones 0, 1 y 2 mantienen su valor nominal; toda puntuación de 3 se convierte a 2.
    Puntos de corte diagnósticos Módulo 4:
    - Corte Espectro Autista (TEA): Puntuación Global (AS + CRR) >= 8 pts
    - Corte Autismo Clínico: Puntuación Global (AS + CRR) >= 10 pts
    """
    ans_map = _extract_answer_map(answers)

    def _to_alg(val):
        try:
            v = int(val)
        except Exception:
            v = 0
        if v < 0:
            return 0
        return 2 if v >= 3 else v

    as_items = [1, 2, 3, 4, 5, 6, 7, 8]
    crr_items = [9, 10, 11, 12]

    as_alg = sum(_to_alg(ans_map.get(i, 0)) for i in as_items)
    crr_alg = sum(_to_alg(ans_map.get(i, 0)) for i in crr_items)
    total_alg = as_alg + crr_alg

    if total_alg >= 10:
        classification = "Autismo Clínico (ADOS-2 Módulo 4 >= 10 pts)"
        alerta_global = "severo"
        crit_global = "Supera el punto de corte diagnóstico de Autismo Clínico en el Módulo 4 (>= 10)"
    elif total_alg >= 8:
        classification = "Espectro Autista — TEA (ADOS-2 Módulo 4: 8–9 pts)"
        alerta_global = "moderado"
        crit_global = "Supera el punto de corte del Espectro Autista en el Módulo 4 (>= 8)"
    else:
        classification = "Fuera del Espectro Autista / No TEA (ADOS-2 Módulo 4 < 8 pts)"
        alerta_global = "normal"
        crit_global = "Por debajo del umbral diagnóstico algorítmico (valorar posible camuflaje / Masking si hay clínica)"

    subscales_dict = {
        "Dominio A — Afecto Social (Comunicación e Interacción Social Recíproca)": {
            "pd": f"{as_alg} / 16 pts",
            "baremo": "Referencia Espectro >= 6 | Autismo >= 8",
            "nivel": "Elevado (Compatible con Autismo)" if as_alg >= 8 else ("Moderado (Rango Espectro)" if as_alg >= 6 else "Dentro de límites típicos"),
            "criterio": "Evalúa contacto visual (A1), sonrisa recíproca (A2), gestos (A3), expresión facial (A4), disfrute compartido (A5), reciprocidad conversacional (A6), empatía (A7) e iniciativa social (A8).",
            "alerta": "severo" if as_alg >= 8 else ("moderado" if as_alg >= 6 else "normal")
        },
        "Dominio B — Conductas Restringidas y Repetitivas (CRR)": {
            "pd": f"{crr_alg} / 8 pts",
            "baremo": "Referencia Espectro >= 1 | Autismo >= 2",
            "nivel": "Significativo" if crr_alg >= 2 else ("Presente" if crr_alg >= 1 else "Ausente"),
            "criterio": "Evalúa lenguaje pedante/estereotipado o prosodia inusual (B1), intereses altamente circunscritos (B2), manierismos motores (B3) y rigidez cognitiva ante cambios/interrupciones (B4).",
            "alerta": "severo" if crr_alg >= 2 else ("moderado" if crr_alg >= 1 else "normal")
        },
        "Puntuación Global del Algoritmo ADOS-2 (Módulo 4: AS + CRR)": {
            "pd": f"{total_alg} / 24 pts",
            "baremo": "Corte Espectro Autista >= 8 | Corte Autismo >= 10",
            "nivel": classification,
            "criterio": crit_global,
            "alerta": alerta_global
        }
    }

    interpretation = (
        f"SÍNTESIS CLÍNICA Y ALGORÍTMICA ADOS-2 — MÓDULO 4 (ADULTOS CON FLUIDEZ VERBAL):\n"
        f"• Total Dominio A (Afecto Social, A1–A8): {as_alg} / 16 puntos algorítmicos.\n"
        f"• Total Dominio B (Conductas Restringidas y Repetitivas, B1–B4): {crr_alg} / 8 puntos algorítmicos.\n"
        f"• Puntuación Global del Algoritmo (AS + CRR): {total_alg} / 24 puntos.\n"
        f"• Clasificación Observacional ADOS-2 (Módulo 4): {classification}.\n\n"
        f"Juicio Clínico e Integración Diagnóstica:\n"
        + (
            "La observación conductual estructurada evidencia indicadores clínicos consistentes con el Trastorno del Espectro Autista (TEA) en la adultez, "
            "destacando particularidades cualitativas en la reciprocidad socioemocional, integración multimodal (mirada-gesto-habla) y patrones de inflexibilidad o intereses circunscritos. "
            "Se recomienda integrar con historia del neurodesarrollo, escalas psicométricas complementarias (AQ, RAADS-R, CAT-Q) y diagnóstico diferencial."
            if total_alg >= 8 else
            "La puntuación algorítmica observada en sesión se ubica por debajo del punto de corte formal del Módulo 4 (< 8 puntos). "
            "En adultos con alta fluidez verbal, debe valorarse cuidadosamente la presencia de estrategias compensatorias o camuflaje social (Masking / CAT-Q) "
            "y contrastar con la historia evolutiva del desarrollo antes de descartar neurodivergencia."
        )
    )

    return float(total_alg), subscales_dict, classification, interpretation




# =========================================================================
# 41. BDDQ (BODY DYSMORPHIC DISORDER QUESTIONNAIRE - K. PHILLIPS)
# =========================================================================
def process_bddq_scoring(answers):
    """
    BDDQ (Body Dysmorphic Disorder Questionnaire - Katharine A. Phillips).
    Cribado rápido de TDC (validado en Colombia y México).
    Ítems:
      1: ¿Está muy preocupado/a por la apariencia de alguna(s) parte(s) de su cuerpo que considera poco atractiva(s)? (0=No, 1=Sí)
      2: ¿Piensa mucho en estos defectos y desearía poder pensar menos en ellos? (0=No, 1=Sí)
      3: ¿Su preocupación principal es únicamente no estar lo suficientemente delgado/a o estar demasiado gordo/a? (0=No, 1=Sí -> diferencial TCA)
      4: ¿Esta preocupación le causa malestar, angustia o sufrimiento significativo? (0=No, 1=Sí)
      5: ¿Interfiere con su vida social, relaciones o actividades cotidianas? (0=No, 1=Sí)
      6: ¿Interfiere con su trabajo, estudios o desempeño diario? (0=No, 1=Sí)
      7: ¿Cuánto tiempo al día dedica a pensar en su apariencia o realizar rituales (espejo, camuflaje, comprobar)? (0=<1h, 1=1-3h, 2=>3h)
    Criterio oficial Phillips:
      Positivo para TDC si: Q1=1 AND Q2=1 AND (Q4=1 OR Q5=1 OR Q6=1) AND Q7>=1 AND Q3=0.
      Si Q3=1 con criterios positivos: Alerta diferencial hacia TCA (Trastorno de Conducta Alimentaria).
    """
    ans_map = _extract_answer_map(answers)
    q1 = ans_map.get(1, 0)
    q2 = ans_map.get(2, 0)
    q3_peso = ans_map.get(3, 0)
    q4 = ans_map.get(4, 0)
    q5 = ans_map.get(5, 0)
    q6 = ans_map.get(6, 0)
    q7_tiempo = ans_map.get(7, 0)

    has_preocupacion = (q1 >= 1 and q2 >= 1)
    has_deterioro = (q4 >= 1 or q5 >= 1 or q6 >= 1)
    has_tiempo = (q7_tiempo >= 1)
    impacto_count = (1 if q4 >= 1 else 0) + (1 if q5 >= 1 else 0) + (1 if q6 >= 1 else 0)

    total_score = float((1 if q1 >= 1 else 0) + (1 if q2 >= 1 else 0) + impacto_count + q7_tiempo)

    if has_preocupacion and has_deterioro and has_tiempo and q3_peso == 0:
        classification = "Cribado Positivo para Probable Trastorno Dismórfico Corporal (TDC)"
        alerta = "severo"
        criterio = "Cumple todos los criterios de cribado BDDQ de Phillips (preocupación + malestar/interferencia + >= 1h/día, no restringido solo al peso)."
    elif has_preocupacion and has_deterioro and has_tiempo and q3_peso >= 1:
        classification = "Cribado Positivo con Foco Exclusivo en Peso/Figura (Evaluar Diferencial TCA)"
        alerta = "moderado"
        criterio = "Presenta preocupación intensa e impacto diario, pero centrado únicamente en el peso/figura; se recomienda evaluar TCA (EAT-26 / EDE-Q / BSQ)."
    elif has_preocupacion and (has_deterioro or has_tiempo):
        classification = "Preocupación Corporal Subclínica / En Riesgo"
        alerta = "leve"
        criterio = "Existen indicadores de preocupación por la apariencia con impacto parcial, sin completar el cribado positivo pleno."
    else:
        classification = "Cribado Negativo para TDC"
        alerta = "normal"
        criterio = "Sin indicadores significativos de Trastorno Dismórfico Corporal."

    tiempo_lbl = {0: "Menos de 1 hora/día", 1: "Entre 1 y 3 horas/día", 2: "Más de 3 horas/día"}.get(q7_tiempo, "No especificado")

    subscales_dict = {
        "Preocupación por Defectos Percibidos (Ítems 1-2)": {
            "pd": f"{(1 if q1 >= 1 else 0) + (1 if q2 >= 1 else 0)} / 2",
            "baremo": "Requiere 2/2 (Sí en ambos)",
            "nivel": "Presente" if has_preocupacion else "Ausente / Parcial",
            "criterio": "Preocupación recurrente y difícil de controlar por rasgos físicos" if has_preocupacion else "Sin preocupación intrusiva marcada",
            "alerta": "severo" if has_preocupacion else "normal"
        },
        "Malestar e Interferencia Funcional (Ítems 4-6)": {
            "pd": f"{impacto_count} / 3 áreas",
            "baremo": "Criterio clínico >= 1 área afectada",
            "nivel": "Significativo" if has_deterioro else "Sin interferencia",
            "criterio": "Impacto en malestar emocional, vida social o desempeño laboral/académico" if has_deterioro else "Sin deterioro funcional reportado",
            "alerta": "severo" if impacto_count >= 2 else ("moderado" if impacto_count == 1 else "normal")
        },
        "Tiempo Diario Dedicado (Ítem 7)": {
            "pd": tiempo_lbl,
            "baremo": "Umbral clínico >= 1 hora/día",
            "nivel": "Clínicamente Elevado" if has_tiempo else "Bajo (< 1h)",
            "criterio": "Cumple criterio temporal DSM-5 (>= 1 hora diaria)" if has_tiempo else "Por debajo del umbral temporal",
            "alerta": "severo" if q7_tiempo >= 2 else ("moderado" if q7_tiempo == 1 else "normal")
        },
        "Criterio Diferencial Peso/Figura (Ítem 3)": {
            "pd": "Sí (foco en peso)" if q3_peso >= 1 else "No (rasgos específicos)",
            "baremo": "Descarte de TCA exclusivo",
            "nivel": "Orientar a evaluación TCA" if q3_peso >= 1 else "Compatible con TDC",
            "criterio": "Si el foco es solo peso/grasa corporal, descartar primero un TCA" if q3_peso >= 1 else "Preocupación no limitada al peso corporal",
            "alerta": "moderado" if q3_peso >= 1 else "normal"
        }
    }

    interpretation = (
        f"INFORME DE CRIBADO BDDQ (BODY DYSMORPHIC DISORDER QUESTIONNAIRE — PHILLIPS):\n"
        f"• Resultado del Cribado: {classification}.\n"
        f"• Tiempo diario dedicado a la apariencia: {tiempo_lbl}.\n"
        f"• Áreas de impacto reportadas: {impacto_count} de 3.\n"
        f"• Criterio Clínico: {criterio}\n\n"
        f"Nota Clínica: El BDDQ es un instrumento de tamizaje altamente sensible. Un resultado positivo debe confirmarse mediante entrevista clínica diagnóstica según criterios DSM-5."
    )
    return total_score, subscales_dict, classification, interpretation


# =========================================================================
# 42. DCQ (DYSMORPHIC CONCERN QUESTIONNAIRE - OOSTHUIZEN ET AL., 1998)
# =========================================================================
def process_dcq_scoring(answers):
    """
    DCQ - Dysmorphic Concern Questionnaire (Oosthuizen et al., 1998).
    7 ítems, escala 0 a 3 (Total 0 a 21 puntos).
    Puntos de corte clínicos:
      0 - 8: Preocupación dismórfica baja / dentro de límites normativos
      9 - 13: Preocupación dismórfica moderada / cribado sensible positivo (>= 9)
      14 - 21: Preocupación dismórfica severa / alta probabilidad de TDC (>= 14)
    """
    ans_map = _extract_answer_map(answers)
    total = sum(ans_map.get(i, 0) for i in range(1, 8))

    if total >= 14:
        classification = "Preocupación Dismórfica Severa (Alta Probabilidad de TDC)"
        alerta = "severo"
        criterio = "Supera el punto de corte estricto (>= 14). Alta probabilidad clínica de Trastorno Dismórfico Corporal."
    elif total >= 9:
        classification = "Preocupación Dismórfica Clínicamente Significativa (Cribado Positivo)"
        alerta = "moderado"
        criterio = "Supera el punto de corte sensible (>= 9). Se recomienda exploración clínica dirigida a TDC."
    elif total >= 5:
        classification = "Preocupación Corporal Leve / Subclínica"
        alerta = "leve"
        criterio = "Insatisfacción o autoobservación moderada sin alcanzar umbral clínico de dismorfia."
    else:
        classification = "Sin Preocupación Dismórfica Significativa"
        alerta = "normal"
        criterio = "Puntuación dentro de parámetros normativos esperables."

    subscales_dict = {
        "Puntuación Global DCQ (7 ítems)": {
            "pd": f"{total} / 21",
            "baremo": "Corte sensible >= 9 | Corte clínico estricto >= 14",
            "nivel": classification,
            "criterio": criterio,
            "alerta": alerta
        }
    }

    interpretation = (
        f"INFORME PSICOMÉTRICO DCQ (DYSMORPHIC CONCERN QUESTIONNAIRE):\n"
        f"• Puntuación Total: {total} / 21 puntos.\n"
        f"• Clasificación Clínica: {classification}.\n"
        f"• Interpretación: {criterio}"
    )
    return float(total), subscales_dict, classification, interpretation


# =========================================================================
# 43. MDDI (MUSCLE DYSMORPHIC DISORDER INVENTORY - HILDEBRANDT / COMPTE)
# =========================================================================
def process_mddi_scoring(answers):
    """
    MDDI (Muscle Dysmorphic Disorder Inventory - Hildebrandt et al., 2004; validación argentina Compte et al.).
    13 ítems, escala Likert 1 (Nunca) a 5 (Siempre). Total: 13 a 65 puntos.
    Subescalas:
      - Deseo de Tamaño (Drive for Size): ítems 1, 4, 5, 6, 8 (5 a 25)
      - Intolerancia a la Apariencia (Appearance Intolerance): ítems 2, 3, 7, 9 (4 a 20)
      - Deterioro Funcional (Functional Impairment): ítems 10, 11, 12, 13 (4 a 20)
    Punto de corte clínico oficial: >= 39 puntos (riesgo clínico de Dismorfia Muscular).
    """
    ans_map = _extract_answer_map(answers)
    dfs_items = [1, 4, 5, 6, 8]
    ai_items = [2, 3, 7, 9]
    fi_items = [10, 11, 12, 13]

    dfs = sum(ans_map.get(i, 1) for i in dfs_items)
    ai = sum(ans_map.get(i, 1) for i in ai_items)
    fi = sum(ans_map.get(i, 1) for i in fi_items)
    total = dfs + ai + fi

    if total >= 39:
        classification = "Riesgo Clínico Elevado de Dismorfia Muscular (MDDI >= 39)"
        alerta = "severo"
        criterio = "Supera el punto de corte clínico (>= 39). Presencia significativa de sintomatología compatible con Dismorfia Muscular."
    elif total >= 31:
        classification = "Sintomatología Moderada / Zona de Riesgo de Dismorfia Muscular"
        alerta = "moderado"
        criterio = "Preocupación marcada por la musculatura y rigidez en el entrenamiento en zona límite."
    else:
        classification = "Sin Indicadores Clínicos de Dismorfia Muscular (< 31)"
        alerta = "normal"
        criterio = "Relación con la musculatura y el ejercicio dentro de rangos esperables."

    subscales_dict = {
        "Deseo de Tamaño Muscular (Drive for Size)": {
            "pd": f"{dfs} / 25",
            "baremo": "Elevado >= 16",
            "nivel": "Elevado" if dfs >= 16 else ("Moderado" if dfs >= 12 else "Normal"),
            "criterio": "Deseo intenso de mayor volumen muscular o percepción de ser demasiado pequeño" if dfs >= 16 else "Parámetros habituales",
            "alerta": "severo" if dfs >= 16 else ("moderado" if dfs >= 12 else "normal")
        },
        "Intolerancia a la Apariencia": {
            "pd": f"{ai} / 20",
            "baremo": "Elevado >= 13",
            "nivel": "Elevado" if ai >= 13 else ("Moderado" if ai >= 10 else "Normal"),
            "criterio": "Rechazo, ansiedad o evitación de exponer el cuerpo" if ai >= 13 else "Parámetros habituales",
            "alerta": "severo" if ai >= 13 else ("moderado" if ai >= 10 else "normal")
        },
        "Deterioro Funcional": {
            "pd": f"{fi} / 20",
            "baremo": "Elevado >= 13",
            "nivel": "Elevado" if fi >= 13 else ("Moderado" if fi >= 10 else "Normal"),
            "criterio": "Interferencia del entrenamiento con la vida social, laboral o bienestar emocional" if fi >= 13 else "Parámetros habituales",
            "alerta": "severo" if fi >= 13 else ("moderado" if fi >= 10 else "normal")
        },
        "Puntuación Total MDDI": {
            "pd": f"{total} / 65",
            "baremo": "Punto de corte clínico >= 39",
            "nivel": classification,
            "criterio": criterio,
            "alerta": alerta
        }
    }

    interpretation = (
        f"INFORME PSICOMÉTRICO MDDI (INVENTARIO DE DISMORFIA MUSCULAR):\n"
        f"• Puntuación Total: {total} / 65 puntos (Punto de corte clínico >= 39).\n"
        f"• Clasificación: {classification}.\n"
        f"• Desglose por Factores: Deseo de Tamaño ({dfs}/25), Intolerancia a la Apariencia ({ai}/20), Deterioro Funcional ({fi}/20).\n\n"
        f"Conclusión Clínica: {criterio}"
    )
    return float(total), subscales_dict, classification, interpretation


# =========================================================================
# 44. SCOFF (CRIBADO BREVE DE TCA - MORGAN ET AL., 1999)
# =========================================================================
def process_scoff_scoring(answers):
    """
    SCOFF (Morgan et al., 1999; validado en Colombia y Latinoamérica).
    5 preguntas dicotómicas (0=No, 1=Sí). Total: 0 a 5.
    Punto de corte oficial: >= 2 respuestas 'Sí' indica probable TCA.
    """
    ans_map = _extract_answer_map(answers)
    total = sum(1 for i in range(1, 6) if ans_map.get(i, 0) >= 1)

    if total >= 2:
        classification = "Cribado Positivo para Probable TCA (SCOFF >= 2)"
        alerta = "severo"
        criterio = "Supera el umbral de tamizaje (>= 2 respuestas afirmativas). Se recomienda evaluación diagnóstica ampliada (EAT-26 / EDE-Q y entrevista clínica)."
    elif total == 1:
        classification = "Señal de Alerta Aislada (SCOFF = 1)"
        alerta = "leve"
        criterio = "No alcanza el punto de corte positivo, pero se sugiere indagar el indicador afirmativo en entrevista."
    else:
        classification = "Cribado Negativo para TCA (SCOFF = 0)"
        alerta = "normal"
        criterio = "Sin indicadores de alerta en el tamizaje rápido de conducta alimentaria."

    subscales_dict = {
        "Puntuación Total SCOFF (5 ítems)": {
            "pd": f"{total} / 5",
            "baremo": "Punto de corte clínico >= 2",
            "nivel": classification,
            "criterio": criterio,
            "alerta": alerta
        }
    }

    interpretation = (
        f"INFORME DE TAMIZAJE SCOFF (TRASTORNOS DE LA CONDUCTA ALIMENTARIA):\n"
        f"• Respuestas Afirmativas: {total} / 5 (Corte positivo >= 2).\n"
        f"• Clasificación: {classification}.\n"
        f"• Recomendación: {criterio}"
    )
    return float(total), subscales_dict, classification, interpretation


# =========================================================================
# 45. EAT-26 (EATING ATTITUDES TEST-26 - GARNER ET AL., 1982)
# =========================================================================
def process_eat26_scoring(answers):
    """
    EAT-26 (Garner et al., 1982; validado en Colombia, México, Argentina, Chile y Perú).
    26 ítems Likert (valores crudos 0=Nunca, 1=Raramente, 2=A veces, 3=A menudo, 4=Muy a menudo, 5=Siempre).
    Baremación oficial Garner:
      - Ítems 1 a 25: 0,1,2 -> 0 pts | 3 -> 1 pt | 4 -> 2 pts | 5 -> 3 pts
      - Ítem 26 (inverso): 5,4,3 -> 0 pts | 2 -> 1 pt | 1 -> 2 pts | 0 -> 3 pts
    Subescalas:
      - Dieta (13 ítems): 1, 6, 7, 10, 11, 12, 14, 16, 17, 22, 23, 24, 25 (0 a 39)
      - Bulimia y Preocupación por la Comida (6 ítems): 3, 4, 9, 18, 21, 26 (0 a 18)
      - Control Oral (7 ítems): 2, 5, 8, 13, 15, 19, 20 (0 a 21)
    Total: 0 a 78 puntos. Punto de corte oficial: >= 20 puntos.
    """
    ans_map = _extract_answer_map(answers)

    def score_item(num):
        raw = ans_map.get(num, 0)
        if num == 26:
            # Inverso: Nunca(0)=3, Raramente(1)=2, A veces(2)=1, A menudo/Muy a menudo/Siempre=0
            return {0: 3, 1: 2, 2: 1}.get(raw, 0)
        else:
            # Directo: Siempre(5)=3, Muy a menudo(4)=2, A menudo(3)=1, resto=0
            return {5: 3, 4: 2, 3: 1}.get(raw, 0)

    dieta_items = [1, 6, 7, 10, 11, 12, 14, 16, 17, 22, 23, 24, 25]
    bulimia_items = [3, 4, 9, 18, 21, 26]
    control_items = [2, 5, 8, 13, 15, 19, 20]

    dieta = sum(score_item(i) for i in dieta_items)
    bulimia = sum(score_item(i) for i in bulimia_items)
    control = sum(score_item(i) for i in control_items)
    total = dieta + bulimia + control

    if total >= 20:
        classification = "Riesgo Clínico Significativo de TCA (EAT-26 >= 20)"
        alerta = "severo"
        criterio = "Supera el punto de corte oficial de Garner (>= 20). Alta presencia de actitudes alimentarias de riesgo; se recomienda entrevista clínica diagnóstica."
    elif total >= 12:
        classification = "Actitudes Alimentarias en Zona de Alerta / Subclínico (12-19 pts)"
        alerta = "moderado"
        criterio = "Presencia moderada de preocupación por dietas o control alimentario sin alcanzar el punto de corte diagnóstico."
    else:
        classification = "Bajo Riesgo de Conducta Alimentaria Disfuncional (< 12 pts)"
        alerta = "normal"
        criterio = "Actitudes hacia la alimentación dentro de parámetros esperables."

    subscales_dict = {
        "Dieta y Restricción (13 ítems)": {
            "pd": f"{dieta} / 39",
            "baremo": "Elevado >= 12",
            "nivel": "Elevado" if dieta >= 12 else ("Moderado" if dieta >= 7 else "Normal"),
            "criterio": "Evitación de alimentos calóricos y preocupación por adelgazar" if dieta >= 12 else "Parámetros habituales",
            "alerta": "severo" if dieta >= 12 else ("moderado" if dieta >= 7 else "normal")
        },
        "Bulimia y Preocupación por la Comida (6 ítems)": {
            "pd": f"{bulimia} / 18",
            "baremo": "Elevado >= 6",
            "nivel": "Elevado" if bulimia >= 6 else ("Moderado" if bulimia >= 3 else "Normal"),
            "criterio": "Pensamientos intrusivos sobre comida, atracones o impulsos purgativos" if bulimia >= 6 else "Parámetros habituales",
            "alerta": "severo" if bulimia >= 6 else ("moderado" if bulimia >= 3 else "normal")
        },
        "Control Oral (7 ítems)": {
            "pd": f"{control} / 21",
            "baremo": "Elevado >= 6",
            "nivel": "Elevado" if control >= 6 else ("Moderado" if control >= 3 else "Normal"),
            "criterio": "Autocontrol rígido sobre la ingesta y percepción de presión externa para comer" if control >= 6 else "Parámetros habituales",
            "alerta": "severo" if control >= 6 else ("moderado" if control >= 3 else "normal")
        },
        "Puntuación Global EAT-26": {
            "pd": f"{total} / 78",
            "baremo": "Punto de corte oficial >= 20",
            "nivel": classification,
            "criterio": criterio,
            "alerta": alerta
        }
    }

    interpretation = (
        f"INFORME PSICOMÉTRICO EAT-26 (EATING ATTITUDES TEST — GARNER):\n"
        f"• Puntuación Total: {total} / 78 puntos (Corte clínico >= 20).\n"
        f"• Clasificación: {classification}.\n"
        f"• Subescalas: Dieta ({dieta}/39), Bulimia y Preocupación por la Comida ({bulimia}/18), Control Oral ({control}/21).\n\n"
        f"Conclusión Clínica: {criterio}"
    )
    return float(total), subscales_dict, classification, interpretation


# =========================================================================
# 46. BSQ (BODY SHAPE QUESTIONNAIRE - 34 ÍTEMS - COOPER ET AL., 1987)
# =========================================================================
def process_bsq_scoring(answers):
    """
    BSQ (Body Shape Questionnaire - 34 ítems - Cooper et al., 1987; validado en México, Colombia y Argentina).
    Escala Likert 1 (Nunca) a 6 (Siempre). Total: 34 a 204 puntos.
    Puntos de corte oficiales (Cooper & Taylor):
      < 81: Sin preocupación por la imagen corporal
      81 - 110: Preocupación leve por la imagen corporal
      111 - 140: Preocupación moderada por la imagen corporal
      > 140: Preocupación extrema / clínicamente severa
    """
    ans_map = _extract_answer_map(answers)
    total = sum(ans_map.get(i, 1) for i in range(1, 35))

    if total > 140:
        classification = "Preocupación Extrema por la Imagen Corporal (> 140 pts)"
        alerta = "severo"
        criterio = "Insatisfacción corporal severa con alto malestar emocional y conductas de evitación; fuerte marcador de vulnerabilidad a TCA."
    elif total >= 111:
        classification = "Preocupación Moderada por la Imagen Corporal (111-140 pts)"
        alerta = "moderado"
        criterio = "Insatisfacción significativa con la silueta que impacta la autoestima y relación con el cuerpo."
    elif total >= 81:
        classification = "Preocupación Leve por la Imagen Corporal (81-110 pts)"
        alerta = "leve"
        criterio = "Incomodidad corporal leve o situacional sin deterioro clínico severo."
    else:
        classification = "Sin Preocupación Significativa por la Imagen Corporal (< 81 pts)"
        alerta = "normal"
        criterio = "Relación con la imagen y figura corporal dentro de parámetros saludables."

    subscales_dict = {
        "Puntuación Global BSQ (34 ítems)": {
            "pd": f"{total} / 204",
            "baremo": "<81 Normal | 81-110 Leve | 111-140 Moderada | >140 Extrema",
            "nivel": classification,
            "criterio": criterio,
            "alerta": alerta
        }
    }

    interpretation = (
        f"INFORME PSICOMÉTRICO BSQ (CUESTIONARIO DE FIGURA CORPORAL — 34 ÍTEMS):\n"
        f"• Puntuación Total: {total} / 204 puntos.\n"
        f"• Clasificación Clínica: {classification}.\n"
        f"• Interpretación: {criterio}"
    )
    return float(total), subscales_dict, classification, interpretation


# =========================================================================
# 47. EDE-Q (EATING DISORDER EXAMINATION QUESTIONNAIRE 6.0 - FAIRBURN)
# =========================================================================
def process_edeq_scoring(answers):
    """
    EDE-Q 6.0 (Fairburn & Beglin, 2008; validado en México UNAM, Chile y Argentina).
    28 ítems evaluando los últimos 28 días:
      - 22 ítems actitudinales (escala 0 a 6) agrupados en 4 subescalas (promedio 0.00 a 6.00):
          * Restricción (5 ítems): 1, 2, 3, 4, 5
          * Preocupación por la Comida (5 ítems): 7, 9, 19, 20, 21
          * Preocupación por la Figura (8 ítems): 6, 8, 10, 11, 23, 26, 27, 28
          * Preocupación por el Peso (5 ítems): 8, 12, 22, 24, 25
      - 6 ítems conductuales de frecuencia en los últimos 28 días (13-18):
          13: Episodios de comer en exceso
          14: Episodios con sensación de pérdida de control (atracones)
          15: Días con atracones
          16: Episodios de vómito autoinducido
          17: Episodios de uso de laxantes
          18: Episodios de ejercicio compulsivo para controlar peso/figura
      - Puntuación Global: promedio de las 4 subescalas (0.00 a 6.00).
        Corte clínico comunitario >= 2.80 | Corte clínico severo >= 4.00.
    """
    ans_map = _extract_answer_map(answers)

    def avg_items(idxs):
        vals = [ans_map.get(i, 0) for i in idxs]
        return round(sum(vals) / len(vals), 2) if vals else 0.0

    restriccion = avg_items([1, 2, 3, 4, 5])
    comida = avg_items([7, 9, 19, 20, 21])
    figura = avg_items([6, 8, 10, 11, 23, 26, 27, 28])
    peso = avg_items([8, 12, 22, 24, 25])
    global_score = round((restriccion + comida + figura + peso) / 4.0, 2)

    # Conductas de frecuencia (ítems 13-18)
    atracones_control = ans_map.get(14, 0)
    vomito = ans_map.get(16, 0)
    laxantes = ans_map.get(17, 0)
    ejercicio_comp = ans_map.get(18, 0)
    has_purga_o_atracon = (atracones_control >= 4 or vomito >= 1 or laxantes >= 1 or ejercicio_comp >= 4)

    if global_score >= 4.0 or (global_score >= 2.8 and has_purga_o_atracon):
        classification = "Psicopatología Alimentaria Clínicamente Significativa (EDE-Q Elevado)"
        alerta = "severo"
        criterio = "Supera el umbral clínico de gravedad del EDE-Q (o combina puntuación elevada con conductas de atracón/purga en los últimos 28 días)."
    elif global_score >= 2.8 or has_purga_o_atracon:
        classification = "Riesgo Clínico Moderado de TCA (EDE-Q >= 2.8 / Conductas de Alerta)"
        alerta = "moderado"
        criterio = "Supera el punto de corte de cribado comunitario (>= 2.8) o reporta episodios conductuales relevantes en los últimos 28 días."
    elif global_score >= 1.8:
        classification = "Preocupación Alimentaria o Corporal Leve"
        alerta = "leve"
        criterio = "Indicadores leves de restricción o preocupación por peso/figura sin alcanzar umbral clínico."
    else:
        classification = "Dentro de Parámetros Normativos (EDE-Q Bajo)"
        alerta = "normal"
        criterio = "Sin indicadores significativos de psicopatología alimentaria en los últimos 28 días."

    def sub_lvl(val):
        if val >= 4.0: return "Clínicamente Elevado", "severo"
        if val >= 2.8: return "Moderado / Alerta", "moderado"
        if val >= 1.8: return "Leve", "leve"
        return "Normal", "normal"

    r_lvl, r_al = sub_lvl(restriccion)
    c_lvl, c_al = sub_lvl(comida)
    f_lvl, f_al = sub_lvl(figura)
    p_lvl, p_al = sub_lvl(peso)

    subscales_dict = {
        "Restricción Alimentaria (Ítems 1-5)": {
            "pd": f"{restriccion:.2f} / 6.00",
            "baremo": "Alerta >= 2.80 | Severo >= 4.00",
            "nivel": r_lvl,
            "criterio": "Intentos deliberados de limitar la ingesta, ayunos o reglas dietéticas rígidas",
            "alerta": r_al
        },
        "Preocupación por la Comida (Ítems 7,9,19-21)": {
            "pd": f"{comida:.2f} / 6.00",
            "baremo": "Alerta >= 2.80 | Severo >= 4.00",
            "nivel": c_lvl,
            "criterio": "Pensamientos intrusivos sobre calorías, miedo a perder el control y culpa al comer",
            "alerta": c_al
        },
        "Preocupación por la Figura (8 ítems)": {
            "pd": f"{figura:.2f} / 6.00",
            "baremo": "Alerta >= 2.80 | Severo >= 4.00",
            "nivel": f_lvl,
            "criterio": "Importancia excesiva de la silueta en la autovaloración y malestar corporal",
            "alerta": f_al
        },
        "Preocupación por el Peso (5 ítems)": {
            "pd": f"{peso:.2f} / 6.00",
            "baremo": "Alerta >= 2.80 | Severo >= 4.00",
            "nivel": p_lvl,
            "criterio": "Deseo intenso de perder peso e impacto del peso en la autoestima",
            "alerta": p_al
        },
        "Conductas de Riesgo (Últimos 28 días)": {
            "pd": f"Atracones: {atracones_control} | Vómito: {vomito} | Laxantes: {laxantes} | Ejerc. comp.: {ejercicio_comp}",
            "baremo": "Frecuencia reportada en últimos 28 días",
            "nivel": "Presencia de Conductas Compensatorias/Atracón" if has_purga_o_atracon else "Sin conductas frecuentes",
            "criterio": "Requiere exploración clínica inmediata de frecuencia e impacto médico" if has_purga_o_atracon else "Sin conductas purgativas o atracones frecuentes",
            "alerta": "severo" if (vomito >= 1 or laxantes >= 1) else ("moderado" if has_purga_o_atracon else "normal")
        },
        "Puntuación Global EDE-Q": {
            "pd": f"{global_score:.2f} / 6.00",
            "baremo": "Cribado >= 2.80 | Clínico Severo >= 4.00",
            "nivel": classification,
            "criterio": criterio,
            "alerta": alerta
        }
    }

    interpretation = (
        f"INFORME PSICOMÉTRICO EDE-Q 6.0 (EATING DISORDER EXAMINATION QUESTIONNAIRE — 28 DÍAS):\n"
        f"• Puntuación Global: {global_score:.2f} / 6.00.\n"
        f"• Clasificación Clínica: {classification}.\n"
        f"• Subescalas: Restricción ({restriccion:.2f}), Preocupación Comida ({comida:.2f}), Preocupación Figura ({figura:.2f}), Preocupación Peso ({peso:.2f}).\n"
        f"• Frecuencia Conductual (28 días): Atracones con pérdida de control={atracones_control}, Vómito={vomito}, Laxantes={laxantes}, Ejercicio compulsivo={ejercicio_comp}.\n\n"
        f"Conclusión Clínica: {criterio}"
    )
    return float(global_score), subscales_dict, classification, interpretation


# =========================================================================
# 48. SDI-2 (INVENTARIO DE DESEO SEXUAL - SPECTOR / MOYANO & SIERRA)
# =========================================================================
def process_sdi2_scoring(answers, patient_info=None):
    """
    SDI-2 (13 ítems, validación española Moyano, Vallejo-Medina & Sierra, 2017):
    - Ítems 1, 2, 10: Frecuencia (0 a 7).
    - Ítems 3-9, 11-13: Intensidad/Importancia (0 a 8).
    - Rango Total: 0 a 101 pts.
    Dimensiones:
    - Deseo Diádico hacia la Pareja (ítems 1, 2, 3, 6, 7, 8, 9 -> máx 54)
    - Deseo Diádico hacia Persona Atractiva (ítems 4, 5 -> máx 16)
    - Deseo Diádico Total (ítems 1-9 -> máx 70)
    - Deseo Solitario (ítems 10, 11, 12, 13 -> máx 31)
    """
    ans_map = _extract_answer_map(answers)

    pareja_items = [1, 2, 3, 6, 7, 8, 9]
    atractiva_items = [4, 5]
    solitario_items = [10, 11, 12, 13]

    deseo_pareja = sum(ans_map.get(i, 0) for i in pareja_items)
    deseo_atractiva = sum(ans_map.get(i, 0) for i in atractiva_items)
    deseo_diadico = deseo_pareja + deseo_atractiva
    deseo_solitario = sum(ans_map.get(i, 0) for i in solitario_items)
    total_score = deseo_diadico + deseo_solitario

    if total_score < 32 or deseo_diadico < 22:
        classification = "Deseo Sexual Bajo / Compatible con Deseo Sexual Hipoactivo"
        alerta_global = "severo"
        criterio = "Puntuación significativamente disminuida en el deseo sexual global y/o diádico. Se recomienda evaluar duración (≥ 6 meses), malestar subjetivo y factores médicos, farmacológicos o relacionales."
    elif total_score < 50:
        classification = "Deseo Sexual Moderado-Bajo"
        alerta_global = "moderado"
        criterio = "Nivel de deseo en rango medio-bajo. Conviene explorar si existe discrepancia de deseo con la pareja, estrés sostenido o inhibidores contextuales."
    elif total_score <= 78:
        classification = "Deseo Sexual Normativo / Saludable"
        alerta_global = "normal"
        criterio = "Nivel de deseo sexual dentro del rango normativo esperado para población adulta."
    else:
        classification = "Deseo Sexual Elevado"
        alerta_global = "normal"
        criterio = "Nivel de deseo sexual alto; clínicamente saludable salvo que se acompañe de malestar o pérdida de control."

    subscales_dict = {
        "Deseo Diádico (Pareja)": {
            "nombre": "Deseo Sexual Diádico hacia la Pareja",
            "pd": f"{deseo_pareja} / 54",
            "baremo": "Bajo < 18 | Medio 18-38 | Alto > 38",
            "nivel": "Bajo (Alerta DSH)" if deseo_pareja < 18 else ("Moderado / Normativo" if deseo_pareja <= 38 else "Elevado"),
            "criterio": "Interés, frecuencia e intensidad del deseo dirigido a la pareja estable.",
            "alerta": "severo" if deseo_pareja < 18 else "normal"
        },
        "Deseo Diádico (Persona Atractiva)": {
            "nombre": "Deseo Diádico hacia Persona Atractiva",
            "pd": f"{deseo_atractiva} / 16",
            "baremo": "Bajo < 4 | Medio 4-11 | Alto > 11",
            "nivel": "Bajo" if deseo_atractiva < 4 else ("Moderado" if deseo_atractiva <= 11 else "Elevado"),
            "criterio": "Activación del deseo sexual ante estímulos externos o personas atractivas.",
            "alerta": "normal"
        },
        "Deseo Diádico Total": {
            "nombre": "Deseo Sexual Diádico Total (Ítems 1-9)",
            "pd": f"{deseo_diadico} / 70",
            "baremo": "Bajo < 22 | Normativo 22-54 | Alto > 54",
            "nivel": "Bajo (Riesgo DSH Diádico)" if deseo_diadico < 22 else ("Normativo" if deseo_diadico <= 54 else "Elevado"),
            "criterio": "Suma global del interés por la actividad sexual compartida.",
            "alerta": "severo" if deseo_diadico < 22 else "normal"
        },
        "Deseo Solitario": {
            "nombre": "Deseo Sexual Solitario / Autoerótico (Ítems 10-13)",
            "pd": f"{deseo_solitario} / 31",
            "baremo": "Bajo < 7 | Medio 7-20 | Alto > 20",
            "nivel": "Bajo" if deseo_solitario < 7 else ("Moderado / Normativo" if deseo_solitario <= 20 else "Elevado"),
            "criterio": "Si el deseo solitario está preservado mientras el diádico es bajo, orienta hacia un DSH situacional/relacional.",
            "alerta": "normal"
        }
    }

    interp = (
        f"INFORME PSICOMÉTRICO SDI-2 (INVENTARIO DE DESEO SEXUAL — MOYANO, VALLEJO-MEDINA & SIERRA):\n"
        f"• Puntuación Total: {total_score} / 101 pts.\n"
        f"• Clasificación Clínica: {classification}.\n"
        f"• Deseo Diádico (Pareja): {deseo_pareja}/54 | Deseo Diádico (Persona Atractiva): {deseo_atractiva}/16 | Deseo Solitario: {deseo_solitario}/31.\n\n"
        f"Conclusión Clínica: {criterio}"
    )
    return float(total_score), subscales_dict, classification, interp


# =========================================================================
# 49. SAI-E (INVENTARIO DE EXCITACIÓN SEXUAL AMPLIADO - HOON / ALUJA)
# =========================================================================
def process_saie_scoring(answers):
    """
    SAI-E (38 ítems: 28 ítems de Excitación Sexual [-1 a 5] + 10 ítems de Ansiedad Sexual [0 a 5]):
    - Excitación Global (ítems 1-28): rango -28 a +140.
      * Juegos previos y Caricias (1, 3, 5, 7, 10, 14, 19)
      * Estimulación Genital y Oral (4, 8, 12, 16, 20, 24, 27)
      * Coito y Orgasmo (6, 11, 15, 21, 25, 28)
      * Exposición y Estímulos Visuales/Fantasía (2, 9, 13, 17, 18, 22, 23, 26)
    - Ansiedad Sexual Asociada (ítems 29-38): rango 0 a 50.
    """
    ans_map = _extract_answer_map(answers)

    exc_total = sum(ans_map.get(i, 0) for i in range(1, 29))
    anx_total = sum(max(0, ans_map.get(i, 0)) for i in range(29, 39))

    caricias = sum(ans_map.get(i, 0) for i in [1, 3, 5, 7, 10, 14, 19])
    genital = sum(ans_map.get(i, 0) for i in [4, 8, 12, 16, 20, 24, 27])
    coito = sum(ans_map.get(i, 0) for i in [6, 11, 15, 21, 25, 28])
    visual = sum(ans_map.get(i, 0) for i in [2, 9, 13, 17, 18, 22, 23, 26])

    if exc_total < 55 and anx_total >= 25:
        classification = "Baja Excitabilidad con Bloqueo Ansioso Significativo"
        alerta = "severo"
        criterio = "Se observa inhibición marcada de la respuesta de excitación acompañada de ansiedad sexual elevada. Se sugiere trabajar primero reducción de ansiedad de desempeño y focalización sensorial."
    elif exc_total < 55:
        classification = "Excitabilidad Sexual Disminuida (Riesgo Clínico)"
        alerta = "severo"
        criterio = "Respuesta de excitación por debajo del rango normativo ante inductores eróticos variados. Conviene explorar factores hormonales, farmacológicos o falta de estimulación adecuada."
    elif anx_total >= 25:
        classification = "Excitabilidad Preservada con Ansiedad Sexual Elevada"
        alerta = "moderado"
        criterio = "La capacidad de excitación se conserva, pero la ansiedad anticipatoria o de desempeño interfiere significativamente en el disfrute."
    elif exc_total < 85:
        classification = "Excitabilidad Sexual Moderada / Funcional"
        alerta = "normal"
        criterio = "Respuesta de excitación dentro de límites funcionales sin bloqueo ansioso marcado."
    else:
        classification = "Alta Excitabilidad Sexual / Respuesta Óptima"
        alerta = "normal"
        criterio = "Alta receptividad ante estímulos eróticos y baja interferencia ansiosa."

    subscales_dict = {
        "Excitación Global (SAI)": {
            "nombre": "Índice Global de Excitación Sexual (Ítems 1-28)",
            "pd": f"{exc_total} / 140",
            "baremo": "Baja < 55 | Moderada 55-84 | Alta >= 85",
            "nivel": "Disminuida" if exc_total < 55 else ("Moderada" if exc_total < 85 else "Alta"),
            "criterio": "Nivel general de excitación subjetiva ante 28 situaciones eróticas.",
            "alerta": "severo" if exc_total < 55 else "normal"
        },
        "Ansiedad Sexual Asociada": {
            "nombre": "Índice de Ansiedad / Inhibición Sexual (Ítems 29-38)",
            "pd": f"{anx_total} / 50",
            "baremo": "Baja < 15 | Moderada 15-24 | Elevada >= 25",
            "nivel": "Elevada (Bloqueo Ansioso)" if anx_total >= 25 else ("Moderada" if anx_total >= 15 else "Baja"),
            "criterio": "Permite discriminar si el bajo deseo/excitación responde a temor, vergüenza o ansiedad de desempeño.",
            "alerta": "severo" if anx_total >= 25 else ("moderado" if anx_total >= 15 else "normal")
        },
        "Juegos Previos y Caricias": {
            "nombre": "Excitación ante Caricias y Juegos Previos",
            "pd": f"{caricias} / 35",
            "baremo": "Rango: -7 a 35",
            "nivel": "Baja" if caricias < 14 else "Funcional / Alta",
            "criterio": "Respuesta a estímulos afectivos, besos y contacto corporal progresivo.",
            "alerta": "moderado" if caricias < 14 else "normal"
        },
        "Estimulación Genital y Oral": {
            "nombre": "Excitación ante Estimulación Genital/Oral",
            "pd": f"{genital} / 35",
            "baremo": "Rango: -7 a 35",
            "nivel": "Baja" if genital < 14 else "Funcional / Alta",
            "criterio": "Respuesta ante estimulación directa manual u oral.",
            "alerta": "moderado" if genital < 14 else "normal"
        },
        "Coito y Orgasmo": {
            "nombre": "Excitación en Coito y Fase Orgásmica",
            "pd": f"{coito} / 30",
            "baremo": "Rango: -6 a 30",
            "nivel": "Baja" if coito < 12 else "Funcional / Alta",
            "criterio": "Respuesta erótica durante el encuentro penetrativo y clímax.",
            "alerta": "moderado" if coito < 12 else "normal"
        },
        "Estímulos Visuales y Fantasía": {
            "nombre": "Excitación ante Estímulos Visuales / Fantasía",
            "pd": f"{visual} / 40",
            "baremo": "Rango: -8 a 40",
            "nivel": "Baja" if visual < 12 else "Funcional / Alta",
            "criterio": "Activación mediante desnudez, literatura, imágenes o fantasías eróticas.",
            "alerta": "normal"
        }
    }

    interp = (
        f"INFORME PSICOMÉTRICO SAI-E (INVENTARIO DE EXCITACIÓN SEXUAL AMPLIADO):\n"
        f"• Excitación Global: {exc_total} / 140 | Ansiedad Sexual Asociada: {anx_total} / 50.\n"
        f"• Clasificación Clínica: {classification}.\n\n"
        f"Conclusión Clínica: {criterio}"
    )
    return float(exc_total), subscales_dict, classification, interp


# =========================================================================
# 50 & 51. GRISS-M Y GRISS-H (GOLOMBOK RUST INVENTORY OF SEXUAL SATISFACTION)
# =========================================================================
def _griss_to_stanine(raw, cutoffs):
    """Convierte puntuación directa a estanino 1..9 usando tabla de 8 puntos de corte."""
    for idx, c in enumerate(cutoffs):
        if raw <= c:
            return idx + 1
    return 9

def process_griss_scoring(answers, version='M'):
    """
    GRISS (Golombok & Rust, 1986) — 28 ítems (0=Nunca a 4=Siempre).
    Ítems con redacción positiva se invierten (4 - val) para que mayor puntaje = mayor dificultad.
    Conversión a Estaninos (1-9): Estanino >= 5 indica dificultad clínicamente significativa.
    """
    ans_map = _extract_answer_map(answers)
    is_mujer = str(version).upper().startswith('M')

    # Ítems redactados en sentido positivo (se invierten: 4 - val)
    if is_mujer:
        reverse_items = {1, 3, 5, 6, 8, 12, 13, 15, 16, 17, 19, 21, 24, 26}
        subscale_map = {
            "Infrecuencia": ([1, 15], [1, 2, 3, 4, 5, 6, 6, 7]),
            "No Comunicación": ([6, 19], [0, 1, 2, 3, 4, 5, 6, 7]),
            "Insatisfacción": ([4, 11, 18, 25], [1, 2, 4, 5, 7, 9, 11, 13]),
            "Evitación": ([2, 9, 16, 23], [0, 1, 2, 3, 5, 7, 9, 11]),
            "No Sensualidad": ([3, 10, 17, 24], [0, 1, 2, 4, 6, 8, 10, 12]),
            "Vaginismo": ([7, 14, 21, 28], [0, 1, 2, 4, 6, 8, 10, 12]),
            "Anorgasmia": ([5, 12, 20, 26], [1, 2, 4, 6, 8, 10, 12, 14])
        }
        global_cutoffs = [14, 21, 28, 35, 43, 51, 60, 70]
        label_ver = "Versión Mujer (GRISS-M)"
    else:
        reverse_items = {1, 3, 5, 6, 8, 12, 13, 15, 16, 17, 19, 21, 24, 26}
        subscale_map = {
            "Infrecuencia": ([1, 15], [1, 2, 3, 4, 5, 6, 6, 7]),
            "No Comunicación": ([6, 19], [0, 1, 2, 3, 4, 5, 6, 7]),
            "Insatisfacción": ([4, 11, 18, 25], [1, 2, 4, 5, 7, 9, 11, 13]),
            "Evitación": ([2, 9, 16, 23], [0, 1, 2, 3, 4, 6, 8, 10]),
            "No Sensualidad": ([3, 10, 17, 24], [0, 1, 2, 4, 6, 8, 10, 12]),
            "Disfunción Eréctil (Impotencia)": ([7, 14, 21, 28], [0, 1, 2, 3, 5, 7, 9, 11]),
            "Eyaculación Precoz": ([5, 12, 20, 26], [1, 2, 4, 5, 7, 9, 11, 13])
        }
        global_cutoffs = [13, 19, 26, 33, 41, 49, 58, 68]
        label_ver = "Versión Hombre (GRISS-H)"

    def item_score(idx):
        v = ans_map.get(idx, 0)
        return (4 - v) if idx in reverse_items else v

    total_raw = sum(item_score(i) for i in range(1, 29))
    total_stanine = _griss_to_stanine(total_raw, global_cutoffs)

    subscales_dict = {}
    affected_areas = []
    for sub_name, (items_idx, cuts) in subscale_map.items():
        raw_sub = sum(item_score(i) for i in items_idx)
        max_sub = len(items_idx) * 4
        stan = _griss_to_stanine(raw_sub, cuts)
        is_prob = stan >= 5
        if is_prob:
            affected_areas.append(f"{sub_name} (Estanino {stan})")
        subscales_dict[sub_name] = {
            "nombre": sub_name,
            "pd": f"{raw_sub}/{max_sub} | Estanino {stan}/9",
            "baremo": "Estanino 1-4: Normal | >= 5: Dificultad Clínica",
            "nivel": "Dificultad Severa" if stan >= 7 else ("Dificultad Clínica" if stan >= 5 else "Dentro de la Norma"),
            "criterio": "Área sexual clínicamente comprometida que requiere abordaje terapéutico." if is_prob else "Funcionamiento sexual adecuado en esta subescala.",
            "alerta": "severo" if stan >= 7 else ("moderado" if stan >= 5 else "normal")
        }

    subscales_dict["Escala Global GRISS"] = {
        "nombre": f"Puntuación Global {label_ver}",
        "pd": f"{total_raw}/112 | Estanino {total_stanine}/9",
        "baremo": "Estanino >= 5: Insatisfacción/Disfunción Significativa",
        "nivel": "Disfunción / Insatisfacción Severa" if total_stanine >= 7 else ("Dificultad Sexual Clínica" if total_stanine >= 5 else "Satisfacción Sexual Normativa"),
        "criterio": "Índice general de presencia y severidad de dificultades en la relación sexual.",
        "alerta": "severo" if total_stanine >= 7 else ("moderado" if total_stanine >= 5 else "normal")
    }

    if total_stanine >= 7:
        classification = f"Disfunción / Insatisfacción Sexual Severa (Estanino {total_stanine}/9)"
    elif total_stanine >= 5:
        classification = f"Dificultades Sexuales Clínicamente Significativas (Estanino {total_stanine}/9)"
    elif affected_areas:
        classification = f"Satisfacción Global Normativa con Áreas Focales Afectadas (Estanino {total_stanine}/9)"
    else:
        classification = f"Satisfacción Sexual Normativa / Funcional (Estanino {total_stanine}/9)"

    areas_str = ", ".join(affected_areas) if affected_areas else "Ninguna subescala supera el punto de corte (Estanino >= 5)."
    interp = (
        f"INFORME PSICOMÉTRICO GRISS — {label_ver.upper()}:\n"
        f"• Puntuación Directa Global: {total_raw}/112 | Estanino Global: {total_stanine}/9.\n"
        f"• Clasificación Clínica: {classification}.\n"
        f"• Subescalas en Rango Clínico (Estanino >= 5): {areas_str}\n"
    )
    return float(total_stanine), subscales_dict, classification, interp


# =========================================================================
# 52. IIS (INVENTARIO DE INTERACCIÓN SEXUAL - LOPICCOLO & STEGER)
# =========================================================================
def process_iis_scoring(answers):
    """
    IIS (21 ítems, escala 1 a 6):
    - Ítems 1-17: Satisfacción y disfrute en 17 conductas eróticas de interacción en pareja (rango 17-102).
    - Ítems 18-21: Comunicación erótica, acuerdo en frecuencia y comodidad expresiva (rango 4-24).
    - Total Global: 21 a 126 pts (mayor puntaje = mayor satisfacción e interacción sexual saludable).
    """
    ans_map = _extract_answer_map(answers)

    inter_score = sum(ans_map.get(i, 1) for i in range(1, 18))
    com_score = sum(ans_map.get(i, 1) for i in range(18, 22))
    total_score = inter_score + com_score
    pct = round((total_score - 21) / 105.0 * 100, 1)

    if pct < 40:
        classification = "Insatisfacción Marcada en la Interacción Sexual de Pareja"
        alerta = "severo"
        criterio = "Baja satisfacción en las conductas eróticas compartidas y/o dificultad relevante en la comunicación sexual. Sugiere intervención en terapia sexual de pareja."
    elif pct < 65:
        classification = "Satisfacción Moderada / Áreas de Mejora en la Interacción"
        alerta = "moderado"
        criterio = "Existen conductas satisfactorias, pero también discrepancias o aspectos de comunicación erótica susceptibles de trabajarse en sesión."
    else:
        classification = "Interacción Sexual Satisfactoria y Saludable"
        alerta = "normal"
        criterio = "Buen nivel de disfrute compartido, reciprocidad y comunicación sexual en la relación."

    subscales_dict = {
        "Satisfacción en Conductas Eróticas": {
            "nombre": "Satisfacción en 17 Conductas Eróticas (Ítems 1-17)",
            "pd": f"{inter_score} / 102",
            "baremo": "Baja < 52 | Moderada 52-74 | Alta >= 75",
            "nivel": "Baja" if inter_score < 52 else ("Moderada" if inter_score < 75 else "Satisfactoria / Alta"),
            "criterio": "Grado de disfrute en besos, caricias, estimulación mutua y coito.",
            "alerta": "severo" if inter_score < 52 else ("moderado" if inter_score < 75 else "normal")
        },
        "Comunicación y Acuerdos Eróticos": {
            "nombre": "Comunicación y Reciprocidad Sexual (Ítems 18-21)",
            "pd": f"{com_score} / 24",
            "baremo": "Baja < 12 | Moderada 12-17 | Alta >= 18",
            "nivel": "Dificultad en Comunicación" if com_score < 12 else ("Moderada" if com_score < 18 else "Comunicación Abierta"),
            "criterio": "Facilidad para expresar deseos, límites y negociar frecuencia con la pareja.",
            "alerta": "severo" if com_score < 12 else ("moderado" if com_score < 18 else "normal")
        }
    }

    interp = (
        f"INFORME PSICOMÉTRICO IIS (INVENTARIO DE INTERACCIÓN SEXUAL — LOPICCOLO & STEGER):\n"
        f"• Puntuación Total: {total_score}/126 ({pct}% de satisfacción).\n"
        f"• Clasificación: {classification}.\n"
        f"• Conductas Eróticas: {inter_score}/102 | Comunicación Sexual: {com_score}/24.\n\n"
        f"Conclusión Clínica: {criterio}"
    )
    return float(total_score), subscales_dict, classification, interp


# =========================================================================
# 53. WSID (WOMEN'S SEXUAL INTEREST DIAGNOSTIC INTERVIEW - DEROGATIS)
# =========================================================================
def process_wsid_scoring(answers):
    """
    WSID (Entrevista Clínica Estructurada de 10 ítems codificados por el terapeuta):
    - Ítems 1-5: Déficit de deseo, fantasías y receptividad (0=Ausente/Normal, 1=Leve, 2=Marcado/Clínico) -> Criterio A
    - Ítem 6: Duración >= 6 meses (0=No, 2=Sí) -> Criterio B
    - Ítems 7-8: Curso y generalización (registro descriptivo)
    - Ítem 9: Malestar personal clínicamente significativo (0=No, 1=Leve, 2=Significativo) -> Criterio C
    - Ítem 10: Descarte de causas médicas, farmacológicas o trastorno primario (0=Sí existe causa explicativa [excluye], 2=Descartado [cumple criterio D]) -> Criterio D
    """
    ans_map = _extract_answer_map(answers)

    crit_a_score = sum(ans_map.get(i, 0) for i in range(1, 6))
    crit_a = crit_a_score >= 5
    crit_b = ans_map.get(6, 0) >= 2
    crit_c = ans_map.get(9, 0) >= 2
    crit_d = ans_map.get(10, 0) >= 2

    total_criteria = sum([1 if crit_a else 0, 1 if crit_b else 0, 1 if crit_c else 0, 1 if crit_d else 0])

    if crit_a and crit_b and crit_c and crit_d:
        classification = "Compatible con Diagnóstico de Deseo Sexual Hipoactivo (DSH / HSDD)"
        alerta = "severo"
        criterio = "Se cumplen los 4 criterios diagnósticos centrales (déficit persistente de deseo/fantasías ≥ 6 meses, malestar personal significativo y exclusión de causas médicas/farmacológicas primarias)."
    elif crit_a and crit_c and not crit_d:
        classification = "Bajo Deseo Secundario a Causa Médica, Farmacológica o Relacional"
        alerta = "moderado"
        criterio = "Existe bajo deseo con malestar significativo, pero requiere atender primero el factor médico, farmacológico o relacional identificado."
    elif crit_a:
        classification = "Deseo Sexual Disminuido Subclínico / Situacional"
        alerta = "moderado"
        criterio = "Se reporta disminución del deseo sin cumplir simultáneamente duración ≥ 6 meses y malestar personal clínicamente significativo."
    else:
        classification = "No Compatible con Deseo Sexual Hipoactivo (Sin Criterio Clínico)"
        alerta = "normal"
        criterio = "Los indicadores evaluados en la entrevista WSID no sugieren un Trastorno de Deseo Sexual Hipoactivo."

    subscales_dict = {
        "Criterio A (Déficit de Deseo/Fantasías)": {
            "nombre": "Criterio A — Déficit de Deseo, Fantasías y Receptividad",
            "pd": f"{crit_a_score} / 10",
            "baremo": "Cumple si >= 5 pts",
            "nivel": "Cumple Criterio" if crit_a else "No cumple",
            "criterio": "Evaluación de interés sexual, fantasías espontáneas y receptividad.",
            "alerta": "severo" if crit_a else "normal"
        },
        "Criterio B (Persistencia >= 6 meses)": {
            "nombre": "Criterio B — Duración Persistente",
            "pd": "Sí" if crit_b else "No",
            "baremo": "Requerido: >= 6 meses",
            "nivel": "Cumple Criterio" if crit_b else "No cumple",
            "criterio": "Persistencia temporal del bajo deseo.",
            "alerta": "moderado" if crit_b else "normal"
        },
        "Criterio C (Malestar Personal)": {
            "nombre": "Criterio C — Malestar Subjetivo Significativo",
            "pd": "Significativo" if crit_c else "Ausente / Leve",
            "baremo": "Indispensable para diagnóstico clínico",
            "nivel": "Cumple Criterio" if crit_c else "No cumple",
            "criterio": "Angustia o preocupación personal generada por el bajo deseo.",
            "alerta": "severo" if crit_c else "normal"
        },
        "Criterio D (Exclusión Diferencial)": {
            "nombre": "Criterio D — Descarte Médico/Farmacológico",
            "pd": "Causas descartadas" if crit_d else "Existe factor secundario",
            "baremo": "Requerido para DSH primario",
            "nivel": "Cumple Criterio" if crit_d else "Factor secundario presente",
            "criterio": "Descarta que el cuadro se explique mejor por fármacos, patología médica o conflicto severo.",
            "alerta": "normal" if crit_d else "moderado"
        }
    }

    interp = (
        f"SÍNTESIS CLÍNICA WSID (WOMEN'S SEXUAL INTEREST DIAGNOSTIC INTERVIEW — DEROGATIS):\n"
        f"• Criterios Diagnósticos Cumplidos: {total_criteria} / 4.\n"
        f"• Conclusión Diagnóstica: {classification}.\n\n"
        f"Observación Clínica: {criterio}"
    )
    return float(total_criteria), subscales_dict, classification, interp


# =========================================================================
# 54. PFSF (PROFILE OF FEMALE SEXUAL FUNCTION - MCHORNEY / DEROGATIS, 37 ÍTEMS)
# =========================================================================
def process_pfsf_scoring(answers):
    """
    PFSF (37 ítems, escala 1=Nunca a 6=Siempre sobre los últimos 30 días):
    Ítems negativos (reverse=True) se invierten (7 - val) para que mayor puntaje = mejor función.
    Cada dominio se transforma a escala estandarizada 0-100: ((prom - 1) / 5) * 100.
    7 Dominios Oficiales:
    - Deseo Sexual (ítems 1-9) — corte clínico < 40 (indicador DSH/HSDD)
    - Excitación (ítems 10-12)
    - Orgasmo (ítems 13-16)
    - Placer Sexual (ítems 17-23)
    - Preocupaciones Sexuales (ítems 24-26, todos inversos -> 100 = sin preocupación)
    - Respuesta Sexual (ítems 27-33)
    - Imagen Propia Sexual (ítems 34-37)
    """
    ans_map = _extract_answer_map(answers)

    reverse_items = {3, 7, 11, 15, 20, 24, 25, 26, 30, 35, 37}
    domains = [
        ("Deseo Sexual", list(range(1, 10)), "Interés, pensamientos y disposición hacia la actividad sexual (Corte clínico DSH: < 40)."),
        ("Excitación", list(range(10, 13)), "Respuesta física y subjetiva de excitación y lubricación."),
        ("Orgasmo", list(range(13, 17)), "Facilidad, intensidad y satisfacción en la fase orgásmica."),
        ("Placer Sexual", list(range(17, 24)), "Disfrute erótico y gratificación durante los encuentros."),
        ("Preocupaciones Sexuales", list(range(24, 27)), "Ausencia de angustia, estrés o preocupación ante la falta de deseo/respuesta (100 = sin malestar)."),
        ("Respuesta Sexual", list(range(27, 34)), "Receptividad y respuesta afectivo-erótica ante los acercamientos de la pareja."),
        ("Imagen Propia Sexual", list(range(34, 38)), "Sentirse sexualmente atractiva, deseable y segura con el propio cuerpo.")
    ]

    def score_item(i):
        v = ans_map.get(i, 1)
        return (7 - v) if i in reverse_items else v

    subscales_dict = {}
    domain_scores = []
    deseo_score = 0.0
    excitacion_score = 0.0
    affected = []

    for dom_name, idxs, desc in domains:
        vals = [score_item(i) for i in idxs]
        avg = sum(vals) / float(len(vals))
        pct = round(((avg - 1.0) / 5.0) * 100.0, 1)
        domain_scores.append(pct)
        if dom_name == "Deseo Sexual":
            deseo_score = pct
        elif dom_name == "Excitación":
            excitacion_score = pct

        if pct < 40:
            lvl, al = "Deterioro Clínico (< 40)", "severo"
            affected.append(f"{dom_name} ({pct}/100)")
        elif pct < 60:
            lvl, al = "Disminución Moderada (40-59)", "moderado"
        else:
            lvl, al = "Función Preservada (>= 60)", "normal"

        subscales_dict[dom_name] = {
            "nombre": dom_name,
            "pd": f"{pct} / 100",
            "baremo": "0-39: Deterioro Clínico | 40-59: Moderado | >= 60: Funcional",
            "nivel": lvl,
            "criterio": desc,
            "alerta": al
        }

    global_score = round(sum(domain_scores) / float(len(domain_scores)), 1)

    if deseo_score < 40 or excitacion_score < 40 or global_score < 45:
        classification = "Alteración Clínicamente Significativa de la Función Sexual Femenina"
        criterio = "Se identifican dominios por debajo del punto de corte clínico (< 40/100), especialmente compatibles con dificultad en deseo y/o excitabilidad sexual femenina. Se recomienda correlacionar con entrevista WSID."
    elif global_score < 65:
        classification = "Función Sexual Femenina Moderada / Áreas de Mejora"
        criterio = "Perfil intermedio con dominios preservados y áreas específicas susceptibles de intervención psicosexual."
    else:
        classification = "Función Sexual Femenina Normativa / Saludable"
        criterio = "Puntuaciones globales y por dominio dentro del rango funcional saludable."

    aff_txt = ", ".join(affected) if affected else "Ningún dominio por debajo del punto de corte (< 40)."
    interp = (
        f"INFORME PSICOMÉTRICO PFSF (PERFIL DE LA FUNCIÓN SEXUAL FEMENINA — 37 ÍTEMS, ESCALA 0-100):\n"
        f"• Índice Global PFSF: {global_score} / 100.\n"
        f"• Clasificación Clínica: {classification}.\n"
        f"• Deseo Sexual: {deseo_score}/100 | Excitación: {excitacion_score}/100.\n"
        f"• Dominios en Rango Clínico (< 40): {aff_txt}\n\n"
        f"Conclusión Clínica: {criterio}"
    )
    return float(global_score), subscales_dict, classification, interp


# =========================================================================
# 55. IIEF-15 (ÍNDICE INTERNACIONAL DE FUNCIÓN ERÉCTIL — ROSEN ET AL., 1997)
# =========================================================================
def process_iief15_scoring(answers):
    """
    IIEF-15 (15 ítems, últimas 4 semanas):
    - Función Eréctil (FE): ítems 1, 2, 3, 4, 5, 15 (1-30). Cortes: 26-30 Normal, 22-25 Leve, 17-21 Leve-Mod, 11-16 Mod, <=10 Grave.
    - Función Orgásmica (FO): ítems 9, 10 (0-10)
    - Deseo Sexual (DS): ítems 11, 12 (2-10)
    - Satisfacción Coital (SC): ítems 6, 7, 8 (0-15)
    - Satisfacción Global (SG): ítems 13, 14 (2-10)
    Total: 5-75.
    """
    ans_map = _extract_answer_map(answers)
    fe = sum(ans_map.get(i, 0) for i in (1, 2, 3, 4, 5, 15))
    fo = sum(ans_map.get(i, 0) for i in (9, 10))
    ds = sum(ans_map.get(i, 1) for i in (11, 12))
    sc = sum(ans_map.get(i, 0) for i in (6, 7, 8))
    sg = sum(ans_map.get(i, 1) for i in (13, 14))
    total = fe + fo + ds + sc + sg

    if fe >= 26:
        cls_fe, al_fe = "Sin Disfunción Eréctil (Normal)", "normal"
    elif fe >= 22:
        cls_fe, al_fe = "Disfunción Eréctil Leve", "leve"
    elif fe >= 17:
        cls_fe, al_fe = "Disfunción Eréctil Leve a Moderada", "moderado"
    elif fe >= 11:
        cls_fe, al_fe = "Disfunción Eréctil Moderada", "severo"
    else:
        cls_fe, al_fe = "Disfunción Eréctil Grave", "severo"

    def _dom_status(val, max_v):
        pct = (val / float(max_v)) * 100.0 if max_v else 0
        if pct >= 75:
            return "Conservado / Adecuado", "normal"
        elif pct >= 50:
            return "Disminución Leve-Moderada", "moderado"
        return "Compromiso Clínico Significativo", "severo"

    fo_lvl, fo_al = _dom_status(fo, 10)
    ds_lvl, ds_al = _dom_status(ds, 10)
    sc_lvl, sc_al = _dom_status(sc, 15)
    sg_lvl, sg_al = _dom_status(sg, 10)

    subscales_dict = {
        "Función Eréctil (FE)": {
            "nombre": "Función Eréctil (Ítems 1–5, 15)",
            "pd": f"{fe} / 30",
            "baremo": "26-30 Normal | 22-25 Leve | 17-21 Leve-Mod | 11-16 Mod | <=10 Grave",
            "nivel": cls_fe,
            "criterio": "Dominio diagnóstico principal para estadificación de disfunción eréctil.",
            "alerta": al_fe
        },
        "Función Orgásmica (FO)": {
            "nombre": "Función Orgásmica (Ítems 9–10)",
            "pd": f"{fo} / 10",
            "baremo": "Rango 0–10 (mayor = mejor función)",
            "nivel": fo_lvl,
            "criterio": "Frecuencia de eyaculación y sensación orgásmica ante estimulación sexual.",
            "alerta": fo_al
        },
        "Deseo Sexual (DS)": {
            "nombre": "Deseo Sexual (Ítems 11–12)",
            "pd": f"{ds} / 10",
            "baremo": "Rango 2–10 (mayor = mayor deseo)",
            "nivel": ds_lvl,
            "criterio": "Frecuencia e intensidad del interés y apetito sexual.",
            "alerta": ds_al
        },
        "Satisfacción Coital (SC)": {
            "nombre": "Satisfacción Coital (Ítems 6–8)",
            "pd": f"{sc} / 15",
            "baremo": "Rango 0–15 (mayor = mayor disfrute)",
            "nivel": sc_lvl,
            "criterio": "Frecuencia de intentos, satisfacción y disfrute durante las relaciones sexuales.",
            "alerta": sc_al
        },
        "Satisfacción Global (SG)": {
            "nombre": "Satisfacción Global (Ítems 13–14)",
            "pd": f"{sg} / 10",
            "baremo": "Rango 2–10 (mayor = mayor satisfacción)",
            "nivel": sg_lvl,
            "criterio": "Satisfacción general con la vida sexual y la relación de pareja.",
            "alerta": sg_al
        }
    }

    interp = (
        f"INFORME PSICOMÉTRICO IIEF-15 (ÍNDICE INTERNACIONAL DE FUNCIÓN ERÉCTIL — ROSEN ET AL., 1997):\n"
        f"• Puntuación Total IIEF-15: {total} / 75.\n"
        f"• Dominio Principal — Función Eréctil: {fe} / 30 → {cls_fe}.\n"
        f"• Otros Dominios: Orgásmica {fo}/10 | Deseo {ds}/10 | Satisfacción Coital {sc}/15 | Satisfacción Global {sg}/10.\n\n"
        f"Observación Clínica: Se recomienda correlacionar la severidad eréctil con ansiedad de desempeño, factores vinculares y descarte orgánico/farmacológico."
    )
    return float(fe), subscales_dict, cls_fe, interp


# =========================================================================
# 56. CSFQ-14 (CUESTIONARIO DE CAMBIOS EN EL FUNCIONAMIENTO SEXUAL — CLAYTON, 1997)
# =========================================================================
def process_csfq14_scoring(answers):
    """
    CSFQ-14 (14 ítems, escala 1-5; ítems 10 y 14 inversos -> 6 - val):
    - Placer: ítem 1 (1-5, corte <= 4)
    - Deseo / Frecuencia: ítems 2, 3 (2-10, corte <= 8)
    - Deseo / Interés: ítems 4, 5, 6 (3-15, corte <= 11)
    - Excitación / Erección: ítems 7, 8, 9 (3-15, corte <= 13)
    - Orgasmo / Eyaculación: ítems 11, 12, 13 (3-15, corte <= 13)
    Total (1-14): 14-70. Punto de corte clínico: <= 47 (hombres) / <= 41 (mujeres).
    """
    ans_map = _extract_answer_map(answers)
    rev_items = {10, 14}
    def val(i):
        v = ans_map.get(i, 1)
        return (6 - v) if i in rev_items else v

    placer = val(1)
    deseo_frec = val(2) + val(3)
    deseo_int = val(4) + val(5) + val(6)
    excitacion = val(7) + val(8) + val(9)
    orgasmo = val(11) + val(12) + val(13)
    malestar_inv = val(10) + val(14)
    total = sum(val(i) for i in range(1, 15))

    if total <= 41:
        classification = "Disfunción Sexual Clínicamente Significativa (Bajo Punto de Corte)"
    elif total <= 47:
        classification = "Disfunción Sexual Probable (Bajo Corte Masculino <= 47)"
    else:
        classification = "Funcionamiento Sexual Conservado / Normativo"

    dims = [
        ("Placer", placer, 5, 4, "Satisfacción y disfrute global actual comparado con etapas previas."),
        ("Deseo / Frecuencia", deseo_frec, 10, 8, "Frecuencia de actividad sexual y deseo de participar en ella."),
        ("Deseo / Interés", deseo_int, 15, 11, "Fantasías, interés y disfrute por contenidos o pensamientos eróticos."),
        ("Excitación / Erección", excitacion, 15, 13, "Facilidad para lograr y mantener la excitación física o erección."),
        ("Orgasmo / Eyaculación", orgasmo, 15, 13, "Capacidad, frecuencia y placer en la fase orgásmica/eyaculatoria.")
    ]

    subscales_dict = {}
    affected = []
    for name, sc, mx, cut, desc in dims:
        is_low = sc <= cut
        if is_low:
            affected.append(f"{name} ({sc}/{mx})")
        subscales_dict[name] = {
            "nombre": name,
            "pd": f"{sc} / {mx}",
            "baremo": f"Corte clínico <= {cut}",
            "nivel": "En rango de disfunción" if is_low else "Normativo",
            "criterio": desc,
            "alerta": "severo" if sc <= (cut - 2) else ("moderado" if is_low else "normal")
        }

    subscales_dict["Ausencia de Dolor / Malestar"] = {
        "nombre": "Ausencia de Dolor o Malestar Físico (Ítems 10, 14 inv.)",
        "pd": f"{malestar_inv} / 10",
        "baremo": "Mayor puntaje = menor dolor/molestia",
        "nivel": "Sin malestar relevante" if malestar_inv >= 8 else "Presencia de malestar físico",
        "criterio": "Evalúa dolor durante excitación u orgasmo (puntuado de forma inversa).",
        "alerta": "normal" if malestar_inv >= 8 else "moderado"
    }

    aff_txt = ", ".join(affected) if affected else "Ninguna dimensión por debajo del punto de corte."
    interp = (
        f"INFORME PSICOMÉTRICO CSFQ-14 (CAMBIOS EN EL FUNCIONAMIENTO SEXUAL — CLAYTON ET AL., 1997):\n"
        f"• Puntuación Total CSFQ-14: {total} / 70 (Corte hombres <= 47 | mujeres <= 41).\n"
        f"• Clasificación Clínica: {classification}.\n"
        f"• Dimensiones bajo corte clínico: {aff_txt}\n\n"
        f"Nota Clínica: Útil para monitorizar evolución terapéutica y diferenciar disfunción primaria de efectos secundarios farmacológicos (p. ej. antidepresivos)."
    )
    return float(total), subscales_dict, classification, interp


# =========================================================================
# 57. SEAR (SELF-ESTEEM AND RELATIONSHIP QUESTIONNAIRE — REJAS-GUTIÉRREZ, 2005)
# =========================================================================
def process_sear_scoring(answers):
    """
    SEAR (14 ítems, escala 1-5; ítems 8 y 11 inversos -> 6 - val):
    Transformación oficial 0-100: ((suma - min) / (max - min)) * 100
    - Relación Sexual: ítems 1-8 (8-40)
    - Confianza: ítems 9-14 (6-30)
      * Autoestima: ítems 9-12 (4-20)
      * Relación Global: ítems 13-14 (2-10)
    - Total SEAR: ítems 1-14 (14-70)
    """
    ans_map = _extract_answer_map(answers)
    rev_items = {8, 11}
    def val(i):
        v = ans_map.get(i, 1)
        return (6 - v) if i in rev_items else v

    def to_100(item_ids):
        n = len(item_ids)
        raw = sum(val(i) for i in item_ids)
        return round(((raw - n) / float(4 * n)) * 100.0, 1), raw, 5 * n

    sr_100, sr_raw, sr_max = to_100(list(range(1, 9)))
    conf_100, conf_raw, conf_max = to_100(list(range(9, 15)))
    se_100, se_raw, se_max = to_100(list(range(9, 13)))
    or_100, or_raw, or_max = to_100(list(range(13, 15)))
    tot_100, tot_raw, tot_max = to_100(list(range(1, 15)))

    if tot_100 < 50:
        classification = "Impacto Psicosocial Alto en Autoestima y Relación Sexual"
    elif tot_100 < 75:
        classification = "Impacto Psicosocial Moderado (Áreas de Confianza/Desempeño por Fortalecer)"
    else:
        classification = "Autoestima y Relación Sexual Preservadas / Saludables"

    def _s_lvl(s100):
        if s100 < 50:
            return "Impacto Significativo (< 50)", "severo"
        elif s100 < 75:
            return "Nivel Intermedio (50–74)", "moderado"
        return "Saludable (>= 75)", "normal"

    subscales_dict = {}
    for label, s100, raw, mx, desc in [
        ("Relación Sexual (Ítems 1–8)", sr_100, sr_raw, sr_max, "Confianza eréctil, espontaneidad y satisfacción en la relación sexual."),
        ("Confianza Global (Ítems 9–14)", conf_100, conf_raw, conf_max, "Compuesto de Autoestima personal y satisfacción con la Relación Global."),
        ("Autoestima (Ítems 9–12)", se_100, se_raw, se_max, "Percepción de valía personal, seguridad y sensación de plenitud."),
        ("Relación Global (Ítems 13–14)", or_100, or_raw, or_max, "Satisfacción emocional y afectiva general con la pareja.")
    ]:
        lvl, al = _s_lvl(s100)
        subscales_dict[label] = {
            "nombre": label,
            "pd": f"{s100} / 100 (PD {raw}/{mx})",
            "baremo": "Escala 0–100 (mayor = mejor bienestar)",
            "nivel": lvl,
            "criterio": desc,
            "alerta": al
        }

    interp = (
        f"INFORME PSICOMÉTRICO SEAR (AUTOESTIMA Y RELACIÓN — REJAS-GUTIÉRREZ ET AL., 2005):\n"
        f"• Puntuación Total SEAR: {tot_100} / 100 (PD {tot_raw}/{tot_max}).\n"
        f"• Clasificación Clínica: {classification}.\n"
        f"• Desglose (0–100): Relación Sexual {sr_100} | Confianza {conf_100} (Autoestima {se_100}, Relación Global {or_100}).\n\n"
        f"Observación Clínica: Puntuaciones < 50 en Autoestima o Relación Sexual orientan a trabajar creencias de fracaso, ansiedad anticipatoria y comunicación afectivo-sexual en psicoterapia."
    )
    return float(tot_100), subscales_dict, classification, interp
