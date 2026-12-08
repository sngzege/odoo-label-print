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

3. İlk girişte **Şablon Eşleştirme** penceresi açılır. Etiket şablonunu seçin; alanlar ve logolar otomatik okunur. Değerleri kontrol edip **Kaydet**.

## Kullanım

1. Sipariş, müşteri sipariş referansı veya transfer numarasını yazıp **Getir**.
2. Etiketi alınacak ürünleri işaretleyin. Etiket adedini değiştirmek için adet hücresine çift tıklayın.
3. **PDF İndir**, **Önizle** veya **Yazdır**.

## Kalibrasyon

Baskıda kayma varsa: Ayarlar > **Kalibrasyon** > **Test Yazdır**. Çerçeve her kenardan 1 mm içeride olmalıdır. Kaymayı mm cinsinden girip **Kaydet**.

| Ayar | Açıklama |
|---|---|
| Etiket genişliği / yüksekliği | Kâğıt boyutu |
| Yatay / dikey kaydırma | + sağa / + aşağı |
| Yatay / dikey ölçek | Baskı büyük veya küçük çıkıyorsa |

## Güncelleme

Program açılışta yeni sürümü kontrol eder. Elle kontrol: Ayarlar > **Güncellemeleri Denetle**.

## Ayarlar

Tüm ayarlar `%APPDATA%\OdooLabelPrint` klasöründe tutulur. Şifre, **Şifreyi hatırla** seçiliyse Windows Kimlik Bilgileri Yöneticisi'nde saklanır.
