import cv2
import pytesseract
import sqlite3
import time
import re
import os
import RPi.GPIO as GPIO

# ── Configuração ──────────────────────────────────────────────
PASTA_IMAGENS     = '/home/miguel/sipc/imagens'
PASTA_PROCESSADAS = '/home/miguel/sipc/processadas'
PASTA_PARA_ENVIAR = '/home/miguel/sipc/para_enviar'
DB_PATH           = '/home/miguel/sipc/matriculas.db'

SERVO_PIN         = 18       # GPIO18 (Pin 12) - PWM
DUTY_FECHADO      = 3.0      # Posição fechada (~0°)
DUTY_ABERTO       = 7.5      # Posição aberta (~90°)
TEMPO_ABERTO      = 5        # Segundos que a cancela fica aberta
INTERVALO_DEMO    = 15       # Segundos entre cada matrícula
INTERVALO_RESET   = 120      # Segundos antes de reiniciar o ciclo (2 minutos)

os.makedirs(PASTA_IMAGENS, exist_ok=True)
os.makedirs(PASTA_PROCESSADAS, exist_ok=True)
os.makedirs(PASTA_PARA_ENVIAR, exist_ok=True)

# ── Base de dados ─────────────────────────────────────────────
conn   = sqlite3.connect(DB_PATH)
cursor = conn.cursor()
cursor.execute("""
    CREATE TABLE IF NOT EXISTS autorizadas (
        matricula TEXT PRIMARY KEY
    )
""")
conn.commit()

# ── Servo ─────────────────────────────────────────────────────
GPIO.setmode(GPIO.BCM)
GPIO.setup(SERVO_PIN, GPIO.OUT)
servo = GPIO.PWM(SERVO_PIN, 50)
servo.start(0)  # Sinal desligado — evita espasmos
time.sleep(0.5)
print("✅ Servo iniciado")

def mover_servo(duty, duracao):
    servo.ChangeDutyCycle(duty)
    time.sleep(duracao)
    servo.ChangeDutyCycle(0)  # Desliga sinal após movimento
    time.sleep(0.2)

def abrir_cancela():
    mover_servo(DUTY_ABERTO, TEMPO_ABERTO)
    mover_servo(DUTY_FECHADO, 0.5)

def negar_acesso():
    for _ in range(2):
        mover_servo(DUTY_FECHADO + 0.5, 0.2)
        mover_servo(DUTY_FECHADO, 0.2)

# ── OCR ───────────────────────────────────────────────────────
def normalizar_matricula(texto):
    limpo = texto.replace('-', '').replace(' ', '')
    if len(limpo) == 6:
        return f"{limpo[0:2]}-{limpo[2:4]}-{limpo[4:6]}"
    return texto

def matricula_valida(matricula):
    return bool(re.match(r'^[A-Z0-9]{2}-[A-Z0-9]{2}-[A-Z0-9]{2}$', matricula))

def extrair_matricula(caminho):
    img = cv2.imread(caminho)
    if img is None:
        return ""

    altura, largura = img.shape[:2]
    margem_esq = int(largura * 0.15)
    margem_dir = int(largura * 0.85)
    img_cortada = img[0:altura, margem_esq:margem_dir]

    cinza = cv2.cvtColor(img_cortada, cv2.COLOR_BGR2GRAY)
    cinza = cv2.resize(cinza, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
    cinza = cv2.GaussianBlur(cinza, (3, 3), 0)

    _, thresh_otsu = cv2.threshold(cinza, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    thresh_adapt = cv2.adaptiveThreshold(
        cinza, 255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY, 11, 2
    )

    config = '--psm 7 -c tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'

    texto = pytesseract.image_to_string(thresh_otsu, config=config)
    limpo = re.sub(r'[^A-Z0-9]', '', texto.upper().strip())

    if len(limpo) != 6:
        texto = pytesseract.image_to_string(thresh_adapt, config=config)
        limpo = re.sub(r'[^A-Z0-9]', '', texto.upper().strip())

    return normalizar_matricula(limpo)

# ── Base de dados ─────────────────────────────────────────────
def verificar(matricula):
    cursor.execute("SELECT * FROM autorizadas WHERE matricula = ?", (matricula,))
    return cursor.fetchone() is not None

# ── Processar imagem ──────────────────────────────────────────
def processar(caminho):
    print(f"\n📷 Imagem detetada: {os.path.basename(caminho)}")
    matricula = extrair_matricula(caminho)
    print(f"🔍 Matrícula lida: '{matricula}'")

    if not matricula_valida(matricula):
        print("⚠️  Matrícula inválida — ignorada")
    elif verificar(matricula):
        print("✅ AUTORIZADO - A abrir cancela")
        abrir_cancela()
    else:
        print("❌ NEGADO - Matrícula não autorizada")
        negar_acesso()

    destino = os.path.join(PASTA_PROCESSADAS, os.path.basename(caminho))
    os.rename(caminho, destino)

# ── Fila de demonstração ──────────────────────────────────────
def carregar_proxima_da_fila():
    ficheiros = sorted([
        f for f in os.listdir(PASTA_PARA_ENVIAR)
        if f.lower().endswith(('.jpg', '.jpeg', '.png'))
    ])
    if ficheiros:
        origem = os.path.join(PASTA_PARA_ENVIAR, ficheiros[0])
        destino = os.path.join(PASTA_IMAGENS, ficheiros[0])
        os.rename(origem, destino)
        print(f"📂 Imagem carregada da fila: {ficheiros[0]}")
        return True
    return False

def resetar_ciclo():
    ficheiros = [
        f for f in os.listdir(PASTA_PROCESSADAS)
        if f.lower().endswith(('.jpg', '.jpeg', '.png'))
    ]
    if ficheiros:
        print(f"\n🔄 Ciclo completo — a reiniciar em {INTERVALO_RESET // 60} minutos...")
        time.sleep(INTERVALO_RESET)
        for f in ficheiros:
            origem = os.path.join(PASTA_PROCESSADAS, f)
            destino = os.path.join(PASTA_PARA_ENVIAR, f)
            os.rename(origem, destino)
        print("🔄 Imagens repostas — novo ciclo a começar\n")

# ── Loop principal ────────────────────────────────────────────
print(f"\n👀 A monitorizar: {PASTA_IMAGENS}")
print(f"📂 Fila de demonstração: {PASTA_PARA_ENVIAR}")
print("Sistema pronto...\n")

try:
    while True:
        ficheiros = [
            f for f in os.listdir(PASTA_IMAGENS)
            if f.lower().endswith(('.jpg', '.jpeg', '.png'))
        ]

        if ficheiros:
            caminho_completo = os.path.join(PASTA_IMAGENS, sorted(ficheiros)[0])
            processar(caminho_completo)
            print(f"\n⏳ Próxima matrícula em {INTERVALO_DEMO} segundos...")
            time.sleep(INTERVALO_DEMO)
            carregar_proxima_da_fila()
        else:
            if not carregar_proxima_da_fila():
                # Fila vazia — todas processadas, reiniciar ciclo
                resetar_ciclo()
                time.sleep(2)

except KeyboardInterrupt:
    print("\n🛑 A encerrar...")

finally:
    servo.ChangeDutyCycle(0)
    servo.stop()
    GPIO.cleanup()
    conn.close()
    print("✅ Recursos libertados")
