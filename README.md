# odoo-label-print

## Kurulum

1. [Releases](https://github.com/sngzege/odoo-label-print/releases/latest) sayfasından `OdooLabelPrint_Setup_<sürüm>.exe` dosyasını indirip çalıştırın.
2. Odoo bilgileriyle giriş yapın:

   | Alan | Değer |
   |---|---|
   | Odoo adresi | Odoo'ya giriş yapılan adres |
   | Veritabanı | Odoo veritabanı adı (tek veritabanı varsa boş bırakılabilir) |
   | Kullanıcı | Odoo giriş e-postası |
   | Şifre / API anahtarı | Odoo giriş şifresi |

3. İlk girişte Odoo'daki etiket şablonu otomatik olarak uygulama şablonuna aktarılır.

## Kullanım

1. Sipariş veya sevkiyat numarasını yazıp **Getir**.
2. Etiketi alınacak ürünleri işaretleyin. Etiket adedi ürün miktarıdır; değiştirmek için adet hücresine çift tıklayın veya satır seçiliyken sayı yazın.
3. Önizlemeyi kontrol edip **Yazdır** veya **PDF İndir**. **Yazdır**, etiketi seçili yazıcıya gerçek boyutta doğrudan gönderir.

## Ayarlar

**Düzenle** ile açılır. Değişiklikler **Kaydet** ile saklanır.

| Sekme | İçerik |
|---|---|
| Şablonlar | Yeni, düzenle, kopyala, sil, etkin yap, içe/dışa aktar, Odoo'dan al, şablonların arandığı klasör |
| Kağıt ve Kalibrasyon | Kağıt boyutu, kaydırma, ölçek, test etiketi |
| Yazdırma | Yazıcı, tarih biçimi |
| Genel | Transfer türleri, varsayılan adet, güncelleme kontrolü |

Kalibrasyon: **Test Yazdır** ile basılan çerçeve her kenardan 1 mm içeride olmalıdır. Kayma mm cinsinden girilir (+ sağa, + aşağı).

## Şablon tasarımı

| Öğe | Kullanım |
|---|---|
| Metin | Sabit yazı |
| Değişken | Odoo alanı (ör. `product.default_code`) |
| Barkod / QR Kod | Code 128, EAN-13, QR; değer Odoo alanından veya sabit |
| Görsel | Dosyadan logo veya Odoo görsel alanı |
| Kutu / Çizgi | Çerçeve ve ayırıcılar |

- Öğeler paletten kâğıda sürüklenir veya araç seçilip kâğıt üzerinde çizilir.
- Odoo alanı **Seç** düğmesiyle listeden atanır. Alternatifler virgülle ayrılır; ilk dolu değer kullanılır.
- Kısayollar: `Delete` sil, `Ctrl+Z` geri al, `Ctrl+D` çoğalt, `Ctrl+S` kaydet, ok tuşları kaydır (`Shift` ile 5 kat).
- Hatalı Odoo alanları tasarımcıda kırmızı uyarıyla gösterilir; baskıda boş bırakılır.
- Barkoda uymayan değerler (Code 128'de Türkçe karakter, EAN-13'te hane sayısı) önizlemede ve baskıdan önce uyarılır.

## Güncelleme

Program açılışta yeni sürümü kontrol eder.

## Veriler

Ayarlar ve şablonlar `%APPDATA%\OdooLabelPrint` klasöründe tutulur. Şifre, **Şifreyi hatırla** seçiliyse Windows Kimlik Bilgileri Yöneticisi'nde saklanır.

## Üçüncü taraf bileşenler

Doğrudan yazdırma için kurulumla birlikte [SumatraPDF](https://github.com/sumatrapdfreader/sumatrapdf) (GPLv3) gelir.
