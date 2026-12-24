# ESP32 Yazılımı

Projenin ESP32 tarafı: iki akış sensörünü ve basınç sensörünü okur, değerleri backend'e gönderir ve backend'in cevabına göre röle ile pompayı durdurur. Kaçak tespiti ESP32'de değil, backend'de yapılır.

## Klasörler ve test durumu

"Derleniyor" ifadesi, kodun hatasız derlendiği ama gerçek donanımda henüz denenmediği anlamına gelir.

| Klasör | Görevi | Durum |
|---|---|---|
| `01_ESP32_Test` | Kartın çalıştığını doğrular | Kartta test edildi |
| `02_WiFi_Test` | Wi-Fi bağlantısı | Kartta test edildi |
| `03_HTTP_Test` | Backend'e **örnek** (gerçek olmayan) değerler gönderir | Kartta test edildi |
| `04_FlowSensor_Test` | İki YF-S201 akış sensörünü okur | Derleniyor, sensörle denenmedi, kalibrasyon yapılmadı |
| `05_PressureSensor_Test` | Basınç sensörünü okur | Derleniyor, sensörle denenmedi |
| `06_Alarm_Test` | Backend'e **sahte** bir uyarı gönderir | Kartta test edildi |
| `07_Integrated_System` | Sensörler, Wi-Fi, backend ve pompa rölesi bir arada | Derleniyor. Röle eklenmeden önceki sürüm kartta çalıştı ve Wi-Fi'ye bağlandı; sensör verisi gönderimi ve röle denenmedi |

## Pinler

| Pin | Bağlantı |
|---|---|
| GPIO27 | Akış sensörü 1 (kullanıcı musluğu) |
| GPIO26 | Akış sensörü 2 (ana hat) |
| GPIO34 | Basınç sensörü (0.5-4.5 V, 0-12 bar), 10k / 22k gerilim bölücü ile |
| GPIO25 | Pompa rölesi (öneri, henüz kesinleşmedi) |

ESP32 pinlerine 3.3 V'tan yüksek gerilim verilmemelidir. Akış sensörlerinin bağlantı şekli, çıkış gerilimleri ölçüldükten sonra kesinleşecek.

## Çalıştırma

1. Klasördeki `.ino` dosyasını Arduino IDE ile açın (ESP32 Arduino Core 4.0.0, kart: "ESP32 Dev Module").
2. 02, 03, 06 ve 07 için `YOUR_WIFI_NAME` ve `YOUR_WIFI_PASSWORD` yerine kendi 2.4 GHz ağınızı yazın.
3. 03, 06 ve 07 için sunucu adresindeki IP'yi, backend'in (`app.py`) çalıştığı bilgisayarın IP'si ile değiştirin.
4. Yükleyin ve Serial Monitor'ü 115200 baud ile açın.

**Bu repo herkese açık. Gerçek Wi-Fi adını ve şifresini commit etmeyin.**

## Backend ile iletişim (07)

2 saniyede bir `POST /api/v1/telemetry`:

```json
{"device_id": "ESP32_01", "flow_rate_lpm": 10.00, "pressure_bar": 1.50, "flow1_lpm": 0.00, "flow2_lpm": 10.00}
```

- `flow_rate_lpm` şimdilik akış 2'dir (`MAIN_FLOW_SENSOR` ayarı). Backend şu an `flow1_lpm` ve `flow2_lpm` alanlarını kullanmıyor.
- Cevaptaki `valve_status`: `CLOSED` pompayı durdurur, `OPEN` çalışmasına izin verir.
- Basınç sensörü bağlı değilse veri gönderilmez, yalnızca `GET /api/v1/valve/ESP32_01` ile durum okunur.
- `RELAY_ON_LEVEL` gerçek röle modülünde doğrulanmadı; önce pompa bağlı değilken deneyin.
