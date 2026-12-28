# JD BlenderBridge
Dùng cho Blender live trên Windows. Add-on jd_blenderbridge.py nằm trong scripts/addons của Blender 5.3. Enable JD BlenderBridge ở Preferences nếu chưa bật. Trong 3D Viewport, nhấn N > JD để xem ON/OFF và Start Bridge hoặc Stop Bridge. Cũng có thể vào View > JD BlenderBridge - Start / Stop hoặc nhấn F3 trong viewport rồi tìm JD BlenderBridge. Lệnh này đảo trạng thái. Không tự mở mạng hay tự bật. Khi đã bật, bridge chạy cả khi chuyển file.
CLI tại scripts/jd_blenderbridge.py của skill. PowerShell, thay PID và đường dẫn theo kết quả thực tế.
~~~powershell
$cli="$HOME/.codex/skills/blender-studio/scripts/jd_blenderbridge.py"
Get-Process blender | Select-Object Id,MainWindowTitle
python $cli inspect --pid 2752
python $cli run "F:/path/task.py" --pid 2752 --blend "F:/path/file.blend" --scene "Scene" --edit
python $cli capture --pid 2752 --blend "F:/path/file.blend" --scene "Scene"
~~~
Đọc JSON ok, data và mã thoát. Xác nhận PID, file, scene, dirty, selection và frame trước thao tác. Không chạy script chưa kiểm tra. Bridge có toàn quyền Python của tài khoản hiện tại. Hàng đợi trong LOCALAPPDATA/JD_BlenderBridge theo PID, HMAC theo phiên, không cách ly tiến trình cùng tài khoản. Không chia sẻ session.json.
CLI sao chép một file .py vào scripts riêng rồi dọn khi nhận phản hồi. Dùng đường dẫn tuyệt đối cho dependency, không lưu tham chiếu tới __file__. Gán result dạng JSON hoặc print. Bỏ --edit khi chỉ đọc, đây là quy ước, không phải sandbox. --edit yêu cầu Object Mode và tạo mốc Ctrl-Z cho chỉnh sửa thông thường. Không bảo đảm rollback khi lỗi. Không tự save, reload, đổi file hoặc gọi undo. Capture lấy vùng 3D đầu tiên của scene. Timeout mặc định 12s, có thể tăng --timeout 60. Khi lỗi hay timeout đọc lại trạng thái, kiểm tra tác động trước khi chạy lại. Nếu thiếu bridge xem mcp.md.
