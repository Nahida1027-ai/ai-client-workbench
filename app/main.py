import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import webbrowser
from .store import Store
from .service import Service
from .server import LocalServer,run_worker
from .backup_plan import run_backup_scheduler


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--data-dir',default=str(Path(os.environ.get('LOCALAPPDATA',str(Path.home()))) / 'AIClientWorkbench'))
    parser.add_argument('--port',type=int,default=0)
    parser.add_argument('--headless',action='store_true')
    parser.add_argument('--ready-file')
    parser.add_argument('--backup-once',action='store_true')
    parser.add_argument('--douyin-webhook-port',type=int,help='启用仅供HTTPS反向代理访问的本机抖音回调监听')
    args=parser.parse_args()
    if args.douyin_webhook_port is not None and not 0 <= args.douyin_webhook_port <= 65535:
        parser.error('抖音回调端口无效')
    # Prevent competing desktop instances and duplicate queue workers on the same database.
    directory=Path(args.data_dir);directory.mkdir(parents=True,exist_ok=True)
    import msvcrt
    lock=open(directory/'instance.lock','a+b')
    lock.seek(0,2)
    if not lock.tell():lock.write(b'0');lock.flush()
    lock.seek(0)
    try:msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
    except OSError:
        lock.close()
        if not args.headless and not args.backup_once:
            import tkinter.messagebox as mb
            mb.showinfo('AI获客工作台','此数据目录已有程序运行，请使用已经打开的工作台。')
        return 0
    # Acquire the process lock before any schema migration or database maintenance.
    try:
        return run_locked(args,directory)
    finally:
        lock.close()


def run_locked(args,directory):
    store=Store(directory)
    service=Service(store)
    service.backup_plan.recover()
    if args.backup_once:
        with service.gate.operation():
            result=service.backup_plan.run_due(trigger='windows')
        plan,state=service.backup_plan.state()
        return 1 if plan['enabled'] and plan['mode']=='windows' and (state['last_error'] or result and result['status']!='SUCCEEDED') else 0
    server=LocalServer(service,args.port)
    webhook = None
    if args.douyin_webhook_port is not None:
        from .douyin_webhooks import DouyinWebhookServer
        try:
            webhook = DouyinWebhookServer(service, args.douyin_webhook_port)
        except OSError:
            server.server_close()
            raise
        service.douyin_webhooks.listener_port = webhook.server_port
    server.service.delivery.recover()
    server.service.imports.recover()
    server.service.events.recover()
    stop=threading.Event()
    threading.Thread(target=server.serve_forever,daemon=True).start()
    if webhook:
        threading.Thread(target=webhook.serve_forever, daemon=True).start()
    threading.Thread(target=run_worker,args=(server.service,stop),daemon=True).start()
    backup_thread=threading.Thread(target=run_backup_scheduler,args=(server.service,stop),daemon=True)
    backup_thread.start()
    url=server.origin+'/#launch='+server.launch_key
    if args.ready_file:
        ready = {'url': url, 'pid': os.getpid()}
        if webhook:
            ready['webhook_port'] = webhook.server_port
        Path(args.ready_file).write_text(json.dumps(ready), encoding='utf8')
    def open_ui():
        browser=next((p for p in [Path('C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'),
                    Path('C:/Program Files/Google/Chrome/Application/chrome.exe')] if p.exists()),None)
        if browser:
            subprocess.Popen([str(browser),'--app='+url],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        else:webbrowser.open(url)
    try:
        if args.headless:
            stop.wait()
        else:
            import tkinter as tk
            from tkinter import ttk
            root=tk.Tk();root.title('AI 获客工作台 · 本机服务');root.geometry('450x235');root.resizable(False,False)
            ttk.Label(root,text='AI 获客工作台',font=('Microsoft YaHei UI',18,'bold')).pack(pady=(22,8))
            ttk.Label(root,text='本机服务正在运行 · 关闭管理页面不会停止服务').pack(pady=5)
            ttk.Label(root,text='数据保存在当前 Windows 用户的本机目录').pack(pady=5)
            ttk.Button(root,text='打开管理界面',command=open_ui).pack(pady=12)
            ttk.Button(root,text='停止服务并退出',command=root.destroy).pack()
            root.after(300,open_ui);root.mainloop()
    except KeyboardInterrupt:pass
    finally:
        stop.set();server.shutdown();server.server_close()
        if webhook:
            webhook.shutdown()
            webhook.server_close()
        backup_thread.join(timeout=10)
    return 0


if __name__=='__main__':raise SystemExit(main())
