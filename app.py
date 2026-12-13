import os
from dotenv import load_dotenv
load_dotenv()
import hashlib
import json
from fastapi import FastAPI, File, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from google import genai
from google.genai import types
from pydantic import BaseModel
from fastapi.responses import FileResponse

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# BURAYA GEMINI API ANAHTARINI YAZ
API_KEY = os.getenv("GEMINI_API_KEY")
client = genai.Client(api_key=API_KEY)
kullanilan_gorsel_hashleri = set()
kullanilan_fis_kodlari = set()


class KocIstegi(BaseModel):
    soru: str
    karbon_kg: float
    puan: int
    adim: int
    elektrik_tasarruf_yuzde: int
    su_tasarruf_yuzde: int
    dogalgaz_tasarruf_yuzde: int


@app.post("/fatura-oku")
async def fatura_oku(file: UploadFile = File(...)):
    image_bytes = await file.read()
    fatura_hash = hashlib.sha256(image_bytes).hexdigest()
    if fatura_hash in kullanilan_gorsel_hashleri:
        return {"hata": "Bu fatura görseli daha önce analiz edildi! Aynı faturayla tekrar puan kazanılamaz."}
    kullanilan_gorsel_hashleri.add(fatura_hash)
    mime_type = file.content_type or "image/jpeg"

    prompt = """
    Sen 'YeşilBakiye' sürdürülebilirlik uygulamasının OCR ve Fatura Analiz Yapay Zekasısın.
    Sana yüklenen fatura veya sayaç görselini incele.
    
    Kurallar:
    1. Fatura türünü belirle: "electric" (Elektrik), "water" (Su) veya "gas" (Doğalgaz).
    2. Görselden "bu_ay" (güncel dönem) tüketim miktarını oku (kWh veya m3 cinsinden sayısal değer; tutar TL ile tüketim miktarını karıştırma).
    3. Görselde önceki döneme ait tüketim tablosu/grafiği varsa "gecen_ay" alanına o değeri yaz ve "referans_kullanildi_mi": false yap.
    4. Eğer görselde önceki dönem tüketimi YOKSA (Soğuk Başlangıç / İlk Fatura durumu), Türkiye Hanehalkı Ortalama Referans Değerlerini baz al:
       - Elektrik ("electric") için: 240.0
       - Su ("water") için: 18.0
       - Doğalgaz ("gas") için: 110.0
       Bu durumda "gecen_ay" alanına ilgili referans değerini yaz ve "referans_kullanildi_mi": true döndür.

    Cevabı SADECE aşağıdaki JSON formatında döndür:
    {
      "fatura_turu": "electric",
      "gecen_ay": 240.0,
      "bu_ay": 185.0,
      "referans_kullanildi_mi": true,
      "ai_yorum": "Faturadaki tüketim değişimine göre 1 cümlelik kısa tasarruf tavsiyesi"
    }
    """

    response = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=[
            types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
            prompt
        ],
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0.1
        )
    )

    return json.loads(response.text)


@app.post("/doa-tara")
async def doa_tara(file: UploadFile = File(...)):
    image_bytes = await file.read()
    mime_type = file.content_type or "image/jpeg"

    gorsel_hash = hashlib.sha256(image_bytes).hexdigest()
    if gorsel_hash in kullanilan_gorsel_hashleri:
        return {
            "uygun_mu": False,
            "hata_mesaji": "Güvenlik Uyarısı: Bu görsel (SHA-256 dijital parmak izi eşleşmesi) daha önce sisteme işlenmiş! Aynı fotoğraf tekrar kullanılamaz."
        }

    prompt = """
    Sen 'YeşilBakiye' platformunun DOA (Türkiye Depozito Yönetim Sistemi) Yapay Zeka Görüntü Tanıma ve Güvenlik Motorusun.
    Sana yüklenen fotoğraftaki içecek ambalajlarını (PET plastik şişe, cam şişe, alüminyum kutu) veya DOA iade makinesi fişini analiz et.
    
    Kurallar:
    - Her bir depozitolu ambalaj için ortalama: 0.25 TL depozito iadesi, 15 Yeşil Puan (YP) ve 0.08 kg CO2 tasarrufu hesapla.
    - Eğer fotoğrafta birden fazla şişe/kutu varsa sayısını tahmin edip çarp.
    - Görselde bir DOA fiş kodu, barkod numarası veya üretim seri numarası okunabiliyorsa "tekil_kod" alanına yaz; yoksa null döndür.
    - Eğer görsel geri dönüştürülebilir bir ambalaj veya DOA fişi değilse "uygun_mu": false döndür.

    Cevabı SADECE aşağıdaki JSON formatında ver, başka hiçbir metin yazma:
    {
      "uygun_mu": true,
      "ambalaj_turu": "Örn: PET Plastik Şişe (500 ml) veya Alüminyum İçecek Kutusu",
      "adet": 1,
      "tekil_kod": "Okunan fiş/seri no veya null",
      "depozito_tl": 0.25,
      "kazanilan_puan": 15,
      "karbon_tasarrufu": 0.08,
      "ai_notu": "Geri dönüşüm katkısını öven kısa, motive edici 1 cümle"
    }
    """

    response = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=[
            types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
            prompt
        ],
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0.1
        )
    )

    sonuc = json.loads(response.text)

    if not sonuc.get("uygun_mu", False):
        return {
            "uygun_mu": False,
            "hata_mesaji": "Görselde depozitolu bir ambalaj veya DOA fişi tespit edilemedi."
        }

    tekil_kod = sonuc.get("tekil_kod")
    if tekil_kod and str(tekil_kod).lower() != "null":
        temiz_kod = str(tekil_kod).strip().upper()
        if temiz_kod in kullanilan_fis_kodlari:
            return {
                "uygun_mu": False,
                "hata_mesaji": f"Güvenlik Uyarısı: '{temiz_kod}' numaralı DOA fişi/seri kodu daha önce kullanılmış!"
            }
        kullanilan_fis_kodlari.add(temiz_kod)

    kullanilan_gorsel_hashleri.add(gorsel_hash)
    sonuc["dogrulama_hash"] = gorsel_hash[:12].upper()
    return sonuc


@app.post("/yesil-koc")
async def yesil_koc(veri: KocIstegi):
    prompt = f"""
    Sen 'YeşilBakiye' sürdürülebilir yaşam platformunun kişisel yapay zeka danışmanı 'Yeşil Koç'sun.
    Kullanıcının şu anki canlı cüzdan ve tüketim verileri şunlardır:
    - Bu ay engellenen toplam karbon: {veri.karbon_kg} kg CO2
    - Mevcut Yeşil Puan bakiyesi: {veri.puan} YP
    - Aylık yürüdüğü adım sayısı: {veri.adim} adım
    - Elektrik tasarruf hedefi ilerlemesi: %{veri.elektrik_tasarruf_yuzde}
    - Su tasarruf hedefi ilerlemesi: %{veri.su_tasarruf_yuzde}
    - Doğalgaz tasarruf hedefi ilerlemesi: %{veri.dogalgaz_tasarruf_yuzde}

    Kullanıcının sorusu: "{veri.soru}"

    Görevlerin:
    1. Mutlaka kullanıcının yukarıdaki gerçek sayılarını kullanarak somut bir hesaplama veya gelecek projeksiyonu (örneğin 2030 yılına kadar kaç kg CO2 önleyeceği ve bunun kaç yetişkin ağacın yıllık karbon emilimine eşit olduğu — 1 yetişkin ağaç yılda ortalama 22 kg CO2 emer) yap.
    2. Samimi, motive edici, kısa ve maddeli (maksimum 3-4 cümle veya 3 kısa madde) Türkçe bir yanıt ver. Gereksiz uzun giriş cümleleri kurma, doğrudan kullanıcının verisiyle başla.
    """

    response = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=prompt,
        config=types.GenerateContentConfig(
            temperature=0.4
        )
    )

    return {"cevap": response.text}

@app.get("/")
async def ana_sayfa():
    return FileResponse("index.html")