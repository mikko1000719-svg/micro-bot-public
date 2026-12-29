from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    # 連接到 Devin 的瀏覽器
    browser = p.chromium.connect_over_cdp("http://localhost:29229")
    context = browser.contexts[0]
    page = context.pages[0] if context.pages else context.new_page()

    # 導航到本地應用
    page.goto("http://127.0.0.1:5000")
    print("Navigated to local app")

    # 等待頁面加載
    page.wait_for_load_state("networkidle")

    # 截圖查看登入頁面
    page.screenshot(path="app_login_page.png")
    print("Screenshot saved")

    # 檢查登入頁面元素
    login_form = page.query_selector("#panel")
    if login_form:
        print("Login form found and visible")
    else:
        print("Login form not found")

    # 檢查伺服器 ID 輸入框
    server_id_input = page.query_selector("#serverId")
    if server_id_input:
        print("Server ID input found")
    else:
        print("Server ID input not found")

    # 檢查驗證碼輸入框
    admin_code_input = page.query_selector("#adminCode")
    if admin_code_input:
        print("Admin code input found")
    else:
        print("Admin code input not found")

    # 檢查登入按鈕
    login_button = page.query_selector("button")
    if login_button:
        print("Login button found")
    else:
        print("Login button not found")

    browser.close()
