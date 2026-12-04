"""Dependency-free, modeless Windows API setup window on its own UI thread.

No Unreal API is called here. The editor consumes only non-secret saved/closed
events from poll_events(). Network testing occurs only on an explicit click.
"""
import ctypes
from ctypes import wintypes as w
import os
import queue
import threading
from pathlib import Path
from . import api_settings as settings

_lock=threading.Lock()
_window=None
_events=queue.Queue()


def poll_events():
    result=[]
    while True:
        try:result.append(_events.get_nowait())
        except queue.Empty:return result


def show(save, preset='deepseek'):
    global _window
    if os.name!='nt':raise RuntimeError('API 设置窗口目前支持 Windows 编辑器。')
    values=settings.load(save,preset)  # Validate the file before starting a thread.
    with _lock:
        if _window and _window.thread.is_alive():
            _window.raise_requested.set()
            return False
        _window=_Window(Path(save),values)
        _window.thread.start()
    return True


def close():
    with _lock:window=_window
    if window:
        window.close_requested.set()
        if window.thread is not threading.current_thread():window.thread.join(timeout=1)


class _Window:
    def __init__(self, save, values):
        self.save,self.values=save,dict(values)
        self.thread=threading.Thread(target=self.run,name='XH API Settings',daemon=True)
        self.close_requested=threading.Event();self.raise_requested=threading.Event()
        self.finished=threading.Event();self.results=queue.Queue()
        self.hwnd=None;self.controls={};self.testing=False
        self.provider_names=list(settings.PRESETS)

    def run(self):
        if os.name!='nt':return
        try:self._run_windows()
        except Exception:
            # Do not include exception/config/URLs here: none should enter UE logs.
            _events.put({'event':'error','message':'API 设置窗口未能打开，请稍后重试。','save':str(self.save)})
        finally:
            self.finished.set();self.values.clear()
            _events.put({'event':'closed','save':str(self.save)})

    def _run_windows(self):
        user=ctypes.WinDLL('user32',use_last_error=True)
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        gdi=ctypes.WinDLL('gdi32',use_last_error=True)
        LRESULT=ctypes.c_ssize_t
        WNDPROC=ctypes.WINFUNCTYPE(LRESULT,w.HWND,w.UINT,w.WPARAM,w.LPARAM)
        class WNDCLASS(ctypes.Structure):
            _fields_=[('style',w.UINT),('lpfnWndProc',WNDPROC),('cbClsExtra',ctypes.c_int),
                      ('cbWndExtra',ctypes.c_int),('hInstance',w.HINSTANCE),('hIcon',w.HICON),
                      ('hCursor',w.HANDLE),('hbrBackground',w.HBRUSH),('lpszMenuName',w.LPCWSTR),('lpszClassName',w.LPCWSTR)]
        # All HWND/HMENU/WPARAM/LRESULT values must remain pointer-sized on Win64.
        user.CreateWindowExW.argtypes=[w.DWORD,w.LPCWSTR,w.LPCWSTR,w.DWORD,ctypes.c_int,ctypes.c_int,
            ctypes.c_int,ctypes.c_int,w.HWND,w.HMENU,w.HINSTANCE,w.LPVOID]
        user.CreateWindowExW.restype=w.HWND
        user.DefWindowProcW.argtypes=[w.HWND,w.UINT,w.WPARAM,w.LPARAM];user.DefWindowProcW.restype=LRESULT
        user.SendMessageW.argtypes=[w.HWND,w.UINT,w.WPARAM,w.LPARAM];user.SendMessageW.restype=LRESULT
        user.GetWindowTextLengthW.argtypes=[w.HWND];user.GetWindowTextLengthW.restype=ctypes.c_int
        user.GetWindowTextW.argtypes=[w.HWND,w.LPWSTR,ctypes.c_int];user.GetWindowTextW.restype=ctypes.c_int
        user.SetWindowTextW.argtypes=[w.HWND,w.LPCWSTR]
        user.ShowWindow.argtypes=[w.HWND,ctypes.c_int];user.UpdateWindow.argtypes=[w.HWND]
        user.EnableWindow.argtypes=[w.HWND,w.BOOL];user.DestroyWindow.argtypes=[w.HWND]
        user.InvalidateRect.argtypes=[w.HWND,w.LPVOID,w.BOOL]
        user.PostQuitMessage.argtypes=[ctypes.c_int]
        user.IsDialogMessageW.argtypes=[w.HWND,ctypes.POINTER(w.MSG)];user.IsDialogMessageW.restype=w.BOOL
        user.GetMessageW.argtypes=[ctypes.POINTER(w.MSG),w.HWND,w.UINT,w.UINT];user.GetMessageW.restype=w.BOOL
        user.TranslateMessage.argtypes=[ctypes.POINTER(w.MSG)];user.DispatchMessageW.argtypes=[ctypes.POINTER(w.MSG)]
        user.DispatchMessageW.restype=LRESULT
        user.SetTimer.argtypes=[w.HWND,w.WPARAM,w.UINT,w.LPVOID];user.SetTimer.restype=w.WPARAM
        user.KillTimer.argtypes=[w.HWND,w.WPARAM]
        user.SetFocus.argtypes=[w.HWND];user.SetFocus.restype=w.HWND
        user.LoadCursorW.argtypes=[w.HINSTANCE,ctypes.c_void_p];user.LoadCursorW.restype=w.HANDLE
        user.RegisterClassW.argtypes=[ctypes.POINTER(WNDCLASS)];user.RegisterClassW.restype=w.WORD
        user.UnregisterClassW.argtypes=[w.LPCWSTR,w.HINSTANCE]
        user.GetSystemMetrics.argtypes=[ctypes.c_int];user.GetSystemMetrics.restype=ctypes.c_int
        kernel.GetModuleHandleW.argtypes=[w.LPCWSTR];kernel.GetModuleHandleW.restype=w.HMODULE
        gdi.CreateFontW.argtypes=[ctypes.c_int]*5+[w.DWORD]*8+[w.LPCWSTR]
        gdi.CreateFontW.restype=w.HANDLE
        gdi.DeleteObject.argtypes=[w.HANDLE];gdi.DeleteObject.restype=w.BOOL
        instance=kernel.GetModuleHandleW(None)
        font=gdi.CreateFontW(-17,0,0,0,400,0,0,0,1,0,0,0,0,'Microsoft YaHei UI')
        class_name='XHTranslationApiSettings_'+str(id(self))
        self.user=user
        def text(identifier):
            hwnd=self.controls[identifier]
            buffer=ctypes.create_unicode_buffer(min(user.GetWindowTextLengthW(hwnd),8192)+1)
            user.GetWindowTextW(hwnd,buffer,len(buffer));return buffer.value
        def set_text(identifier,value):user.SetWindowTextW(self.controls[identifier],str(value))
        def send(identifier,message,first=0,second=0):
            if isinstance(second,str):
                buffer=ctypes.create_unicode_buffer(second)
                return user.SendMessageW(self.controls[identifier],message,first,ctypes.cast(buffer,ctypes.c_void_p).value)
            return user.SendMessageW(self.controls[identifier],message,first,second)
        def status(value):set_text(120,value)
        def selected_provider():
            index=send(101,0x147)  # CB_GETCURSEL
            return self.provider_names[index] if 0<=index<len(self.provider_names) else 'deepseek'
        def form():
            values=dict(self.values);provider=selected_provider()
            key=text(102)
            values.update(provider=provider,endpoint=text(104),model=text(105),api_key=key,
                          concurrency=max(1,send(106,0x147)+1),timeout_seconds=text(108),fast_mode=send(107,0xF0)==1)
            if key!=self.values.get('api_key',''):values['api_key_env']=''
            return values
        def on_provider():
            provider=selected_provider();preset=settings.PRESETS[provider]
            set_text(104,preset['endpoint']);set_text(105,preset['model'])
            # Never send the previous provider's credential to a new host.
            set_text(102,'');self.values['api_key_env']=''
            self.values['extra_body']={}
            send(107,0xF1,1)
            help_text=('只需粘贴 DeepSeek API 密钥。地址和模型已填写。' if provider=='deepseek' else
                       '粘贴火山方舟 API 密钥，并填写已开通的模型 ID 或接入点 ID。' if provider=='doubao' else
                       '填入兼容接口的地址、模型 ID 和密钥；可直接粘贴 Base URL。')
            status(help_text)
        def command(identifier,notification):
            if identifier==101 and notification==1:on_provider();return
            if identifier==103:
                send(102,0xCC,0 if send(103,0xF0)==1 else 0x25CF)  # EM_SETPASSWORDCHAR
                user.InvalidateRect(self.controls[102],None,True)
            elif identifier in (2,203):user.DestroyWindow(self.hwnd)
            elif identifier==202:
                values=form()
                try:settings.save(self.save,values)
                except Exception as error:
                    status(settings.safe_error(error,values.get('api_key','')));return
                _events.put({'event':'saved','provider':values['provider'],'save':str(self.save)})
                user.DestroyWindow(self.hwnd)
            elif identifier==201 and not self.testing:
                values=form()
                try:checked=settings.normalize(values)
                except Exception as error:
                    status(settings.safe_error(error,values.get('api_key','')));return
                self.testing=True;user.EnableWindow(self.controls[201],False)
                status('正在测试，只发送固定示例 Sprite Size；此请求可能计费。')
                def test():
                    try:message=settings.test_connection(values)
                    except Exception as error:message=settings.safe_error(error,checked['api_key'])
                    if not self.finished.is_set():self.results.put(message)
                threading.Thread(target=test,name='XH API Connection Test',daemon=True).start()
        @WNDPROC
        def wndproc(hwnd,message,wp,lp):
            try:
                if message==0x111:  # WM_COMMAND
                    command(int(wp)&0xFFFF,(int(wp)>>16)&0xFFFF);return 0
                if message==0x113:  # WM_TIMER
                    if self.close_requested.is_set():user.DestroyWindow(hwnd);return 0
                    if self.raise_requested.is_set():
                        self.raise_requested.clear();user.ShowWindow(hwnd,9)
                    try:
                        while True:status(self.results.get_nowait());self.testing=False;user.EnableWindow(self.controls[201],True)
                    except queue.Empty:pass
                    return 0
                if message==0x10:user.DestroyWindow(hwnd);return 0
                if message==2:user.KillTimer(hwnd,1);user.PostQuitMessage(0);return 0
                return user.DefWindowProcW(hwnd,message,wp,lp)
            except Exception:
                if 120 in self.controls:status('设置未完成，请检查填写内容后重试。')
                return user.DefWindowProcW(hwnd,message,wp,lp)
        wc=WNDCLASS(0,wndproc,0,0,instance,None,user.LoadCursorW(None,ctypes.c_void_p(32512)),w.HBRUSH(6),None,class_name)
        if not user.RegisterClassW(ctypes.byref(wc)):raise ctypes.WinError(ctypes.get_last_error())
        self._callback=wndproc  # Keep the callback alive until the UI thread exits.
        width,height=710,590
        x=max(0,(user.GetSystemMetrics(0)-width)//2);y=max(0,(user.GetSystemMetrics(1)-height)//2)
        self.hwnd=user.CreateWindowExW(0,class_name,'翻译 API 设置',0x00C80000|0x00080000|0x00020000,
            x,y,width,height,None,None,instance,None)
        if not self.hwnd:raise ctypes.WinError(ctypes.get_last_error())
        def control(identifier,kind,label,x,y,width,height,style=0):
            hwnd=user.CreateWindowExW(0x200 if kind=='EDIT' else 0,kind,label,0x40000000|0x10000000|style,
                x,y,width,height,self.hwnd,w.HMENU(identifier),instance,None)
            if not hwnd:raise ctypes.WinError(ctypes.get_last_error())
            self.controls[identifier]=hwnd;user.SendMessageW(hwnd,0x30,font,True)
            return hwnd
        try:
            control(110,'STATIC','选择服务，粘贴密钥，保存后即可使用。',24,18,650,28)
            control(111,'STATIC','API 服务',24,60,115,24)
            control(101,'COMBOBOX','',150,56,510,180,0x00200000|0x10000|3)
            for provider in self.provider_names:send(101,0x143,0,settings.LABELS[provider])
            send(101,0x14E,self.provider_names.index(self.values['provider']))
            control(112,'STATIC','API 密钥',24,108,115,24)
            control(102,'EDIT',str(self.values.get('api_key','')),150,104,510,29,0x10000|0x80|0x20)
            send(102,0xCC,0x25CF);send(102,0xC5,8192)
            control(103,'BUTTON','显示密钥',150,140,120,25,0x10000|3)
            control(113,'STATIC','服务地址与模型（已自动填写，可修改）',24,181,650,26)
            control(114,'STATIC','服务地址',24,220,115,24)
            control(104,'EDIT',str(self.values.get('endpoint','')),150,216,510,29,0x10000|0x80)
            control(115,'STATIC','模型 / 接入点',24,264,120,24)
            control(105,'EDIT',str(self.values.get('model','')),150,260,510,29,0x10000|0x80)
            control(116,'STATIC','并行请求',24,309,115,24)
            control(106,'COMBOBOX','',150,305,110,150,0x10000|3)
            for count in range(1,5):send(106,0x143,0,str(count)+' 路')
            send(106,0x14E,max(0,min(3,int(self.values.get('concurrency',2))-1)))
            control(117,'STATIC','超时（秒）',328,309,120,24)
            control(108,'EDIT',str(self.values.get('timeout_seconds',90)),455,305,90,29,0x10000|0x2000)
            control(107,'BUTTON','优先快速翻译（支持的服务关闭深度思考）',150,349,510,27,0x10000|3)
            send(107,0xF1,1 if self.values.get('fast_mode',True) else 0)
            tip=('只需粘贴 DeepSeek API 密钥。地址和模型已填写。' if self.values['provider']=='deepseek' else
                 '豆包需填写已开通的模型 ID / 接入点 ID。' if self.values['provider']=='doubao' else
                 '请填写接口地址、模型和密钥，兼容原有配置。')
            if self.values.get('api_key_env') and not self.values.get('api_key'):tip+=' 已沿用密钥环境变量，填写新密钥可替换。'
            control(120,'STATIC',tip,24,391,650,54)
            control(118,'STATIC','配置仅保存在当前工程。测试按钮仅发送固定示例，API 可能收费。',24,451,650,28)
            control(201,'BUTTON','测试连接',150,493,140,34,0x10000)
            control(202,'BUTTON','保存并启用',310,493,180,34,0x10000|1)
            control(203,'BUTTON','取消',510,493,150,34,0x10000)
            user.SetTimer(self.hwnd,1,100,None)
            user.ShowWindow(self.hwnd,4);user.UpdateWindow(self.hwnd)
            user.SetFocus(self.controls[102])
            message=w.MSG()
            while True:
                result=user.GetMessageW(ctypes.byref(message),None,0,0)
                if result<=0:break
                if not user.IsDialogMessageW(self.hwnd,ctypes.byref(message)):
                    user.TranslateMessage(ctypes.byref(message));user.DispatchMessageW(ctypes.byref(message))
        finally:
            if self.hwnd:user.DestroyWindow(self.hwnd)
            user.UnregisterClassW(class_name,instance)
            if font:gdi.DeleteObject(font)
