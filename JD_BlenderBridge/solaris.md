# JD BlenderBridge 1.1.6 · Blender → Houdini Solaris

## Thay đổi theo phiên bản

| Phiên bản | Thay đổi |
|---|---|
| 1.1.1 | Lấy version từ tên Blender. Xuất thẳng vào `work/export/vNNN/`, bỏ tầng `JD/<Asset>` và không tự tăng số. |
| 1.1.2 | Mỗi vật liệu có Karma Material Builder và Redshift USD Material Builder riêng. Hai đầu ra nối vào một Collect. |
| 1.1.3 | Nạp USD bên trong Component Geometry, tách render và proxy. Tên Asset làm tiền tố cho file USDC và ảnh đã chép. |
| 1.1.4 | Thay proxy hộp bằng PolyReduce 2.0 với **Percent To Keep = 30**. |
| 1.1.5 | Thêm ô Export version với nút − và +, cho nhập số trực tiếp. |
| 1.1.6 | Thay ô đường dẫn Hython bằng danh sách phiên bản Houdini có trên máy. |

## Xuất từ Blender

1. Nếu thao tác qua Codex trên phiên đang mở, kiểm tra JD_BlenderBridge theo hướng dẫn kết nối trong skill. Khi người dùng tự bấm nút, chức năng xuất vẫn hoạt động lúc Bridge OFF.
2. Kiểm tra file nguồn, scene, frame và mesh. Xuất mesh tĩnh tại frame hiện tại với transform thế giới và modifier đã tính. Mặc định lấy mesh hiện trong view layer và được phép render. **Selected meshes only** giới hạn theo lựa chọn.
3. Vào **3D Viewport → N → JD → Export USD + Houdini Component**. Kiểm tra **Asset** vì tên sau chuẩn hóa dùng cho HIP, USD và ảnh.
4. Chọn **Houdini** trong danh sách. Khi nạp add-on, plugin dò registry SideFX trên Windows, Program Files, HFS và JD_HYTHON. Mặc định ưu tiên JD_HYTHON hợp lệ, sau đó là phiên bản mới nhất. Chọn bản có Redshift tương thích. Bản có Hython vẫn có thể thiếu Redshift. Nếu vừa cài thêm Houdini, nạp lại add-on để làm mới danh sách. Nếu danh sách trống, kiểm tra cài đặt hoặc trỏ JD_HYTHON tới hython.exe rồi khởi động lại Blender.
5. Kiểm tra **Export version** và đường dẫn hiển thị. **Open HIP in new Houdini session** mở HIP vừa tạo bằng bản Houdini đã chọn. Phiên Houdini cũ giữ nguyên. Blender đợi Hython hoàn thành.

## Version và ghi đè

- Dùng tên như `MainStructure_model_v010.blend`. Hậu tố v hoặc V theo sau bằng chữ số, ở cuối tên trước .blend, tách bằng dấu gạch dưới, gạch nối hoặc dấu chấm. Thiếu version thì operator dừng. `Building_v010_final.blend` không hợp lệ.
- Hộp thoại khởi tạo lại theo tên Blender. Nhập `12` hoặc `v012`, hoặc dùng − / + để chọn từ v000. Hộp thoại chuẩn hóa tối thiểu ba chữ số. Script gọi trực tiếp operator mà bỏ export_version sẽ giữ độ dài hậu tố gốc. Muốn đồng nhất hãy truyền rõ `export_version='v012'`.
- Chọn v012 từ file v010 chỉ đổi đích sang `work/export/v012/`. File .blend không đổi tên. Thiếu thư mục tổ tiên work thì dùng export cạnh file. Không tự publish.
- Nếu đích không trống, kiểm tra manifest.json. Trường source phải khớp tên file Blender và asset phải khớp tên Asset. Plugin từ chối nếu thiếu hoặc khác. Không xóa manifest để ép xuất. Chọn đích trống phù hợp với yêu cầu.
- Khi xuất lại cùng đích, plugin dựng trong thư mục tạm trước khi thay các file cùng tên, giữ HIP cũ dạng .bak. File khác có thể còn lại từ lần xuất trước. Kiểm tra chỉnh sửa HIP cần giữ trước khi ghi đè. Nếu timeout, xem tiến trình và log trước khi thử lại. Không chạy hai lần xuất đồng thời vào cùng đích.

## Kiểm tra đầu ra

| Đầu ra | Nội dung cần kiểm tra |
|---|---|
| `<Asset>_Component.hip` | Đuôi theo giấy phép Houdini. Mở lại để xác nhận network và đường dẫn tương đối theo $HIP. |
| `<Asset>_geometry.usdc` | Hình học gốc Y-up, mét, UV st, normals và các subset materialBind. |
| `component/<Asset>.usd` | Stage đã ghép. Kiểm tra defaultPrim, tham chiếu, các layer USDC có tiền tố Asset, FPS và texture sau khi di chuyển cả gói. |
| `tex/<Asset>_*` | Ảnh đã chép, khớp manifest.json. |
| `build.log` | Kiểm tra JD CHECK và JD COMPLETE. Nếu Hython thất bại, xem thêm `export/vNNN_failed.log` nếu có. |

Trong `/stage/JD_Geometry/sopnet/geo`, USD Import nối Unpack USD. Từ đây nhánh default giữ mesh đầy đủ với purpose render. Nhánh proxy đi qua PolyReduce 2.0 với mục tiêu giữ 30% số mặt, purpose proxy. Lần cook đầu vẫn đọc mesh gốc. Đếm mặt riêng theo purpose, tránh cộng hai nhánh.

Trong `/stage/JD_Materials`, kiểm tra hai builder của từng Collect. Nhấn I để xem shader và texture bên trong builder. Kiểm tra JD_Bindings gán đúng subset, đối chiếu mesh render và binding với manifest. Kiểm tra cả hai ngữ cảnh mtlx và Redshift trong USD. Đánh giá hình ảnh bằng IPR riêng cho từng renderer trước khi kết luận lookdev khớp.

## Phạm vi và kiểm thử

Hỗ trợ UV JD_Surface hoặc UV active và một số mạng Principled BSDF dùng ảnh rời cho Color, Roughness, Normal Map, tint Multiply, metallic và emission dạng giá trị. Color dùng sRGB, dữ liệu dùng Raw. Chưa chuyển animation, camera, đèn, instance chưa realize, UV mapping node riêng, UDIM, procedural, displacement hoặc mọi socket tùy biến.

Đã thử MainStructure v009 với 630.078 mặt render, 189.023 mặt proxy, 1.262 binding render, 10 cặp builder và 21 ảnh. Đây là số liệu mẫu. Trên Blender 5.3.1 đã kiểm tra logic chọn version và chuyển đúng Hython cho 22.0.508 và 22.0.466 bằng operator với bước ghi giả lập. Cả hai Hython nhận Redshift StandardMaterial. Chưa kiểm thử xuất trọn quy trình qua giao diện v1.1.6 trên từng bản hoặc so sánh IPR.

## Bảo trì

Cài một file jd_blenderbridge.py. Trong mã nguồn, sửa jd_export.py và jd_component.py rồi đóng gói bằng python pack.py. Khi phát hành, đối chiếu phiên bản và SHA256 của bản đóng gói, add-on đã cài, bộ cài trong assets/JD_BlenderBridge và CLI trong scripts của skill. Đồng bộ tài liệu Solaris và mã SHA256 trong hướng dẫn Bridge. Không ghi đè bản tùy chỉnh chưa đối chiếu.
