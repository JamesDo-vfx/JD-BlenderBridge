# JD BlenderBridge 1.1.5 · Solaris

Trong Blender 5.3, chọn N > JD > Export USD + Houdini Component. Nút xuất hoạt động cả khi bridge điều khiển đang OFF. Chọn Asset và hython.exe của bản Houdini có Redshift. Mặc định xuất các mesh đang hiện, được phép render trong view layer. Chọn Selected meshes only để giới hạn theo selection. Open HIP in new Houdini session mở HIP mới, giữ nguyên phiên Houdini trước đó.

Ô Export version có nút − và +, có thể nhập 12 hoặc v012. Giá trị nhỏ nhất là v000. Chỉ đổi thư mục xuất, giữ nguyên file Blender. Mỗi lần mở hộp thoại, plugin lấy hậu tố vNNN của tên Blender đang mở. MainStructure_model_v009.blend xuất vào work/export/v009/. Nếu không có thư mục work thì dùng export cạnh file. Thiếu version thì dừng. Xuất lại thay các file cùng tên sau khi build thành công, giữ HIP trước đó dạng .bak. Không tự tăng số hay publish. Giữ nguyên cả thư mục khi di chuyển. Mở *_Component.hip để chỉnh /stage. Reference component/<Asset>.usd để đọc gói đã ghép. <Asset>_geometry.usdc chỉ chứa hình học và face subsets. tex/ chứa ảnh, manifest.json ghi frame và map, build.log ghi kết quả. Nếu lỗi kiểm tra log, các phiên bản dở không được dùng để phát hành.

JD_Geometry đọc USD Y-up theo mét. JD_Materials chứa Collect cho từng cặp MaterialX Standard Surface và Redshift Standard Material. JD_Bindings gắn theo materialBind subset. Component Output xuất gói USD. Chọn Karma hoặc Redshift trong Solaris. Máy nhận cần Redshift tương thích để chỉnh node hoặc render Redshift.

Phạm vi là mesh tĩnh tại frame hiện tại, transform thế giới và modifier đã tính, UV JD_Surface hoặc UV active. Dùng ảnh rời và Principled BSDF cho Color, Roughness, Normal Map, tint Multiply như MainStructure, metallic và emission dạng giá trị. Không chuyển animation, camera, đèn, instance chưa realize, UV mapping node riêng, UDIM, procedural, displacement hoặc mọi socket tùy biến. Texture Color dùng sRGB, dữ liệu dùng Raw. Kiểm IPR trước duyệt. Blender đợi Hython hoàn tất khi xuất.

Mã nguồn jd_export.py và jd_component.py được đóng vào jd_blenderbridge.py bằng python pack.py. Chỉ cần cài file jd_blenderbridge.py. JD_HYTHON có thể đặt đường dẫn mặc định khác.

Từ 1.1.2, mỗi Collect nhận một Karma Material Builder và một Redshift USD Material Builder. Nhấn I trên builder để chỉnh các node texture và shader bên trong.

Từ 1.1.4, vào /stage/JD_Geometry/sopnet/geo để chỉnh USD Import và Unpack USD. Nhánh default xuất purpose render với mesh đầy đủ và các subset materialBind. Nhánh proxy dùng PolyReduce 2.0 trực tiếp từ Unpack USD với Percent To Keep = 30. Mức này tính theo số mặt polygon. Chọn purpose proxy để xem bố cục, render để xem chi tiết. Lần cook đầu vẫn đọc mesh gốc. Tên Asset đã chuẩn hóa làm tiền tố cho mọi file .usdc và ảnh trong tex/. HIP cũ giữ nguyên cho tới khi xuất lại và mở lại HIP vừa tạo.
