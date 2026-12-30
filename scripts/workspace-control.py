import os
import tkinter as tk
from tkinter import messagebox
from pathlib import Path

TEMP = Path(os.environ.get("RUNNER_TEMP", os.environ.get("TEMP", ".")))
REQUEST = TEMP / "workspace-save-request.flag"
STATUS = TEMP / "workspace-save-status.txt"

BG = "#f4f6f8"
GREEN = "#18734b"

class WorkspaceControl(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("שמירת סביבת העבודה")
        self.geometry("470x245")
        self.resizable(False, False)
        self.configure(bg=BG)
        self.attributes("-topmost", True)

        tk.Label(
            self, text="שמירת סביבת העבודה", bg=BG, fg="#17212b",
            font=("Segoe UI", 17, "bold")
        ).pack(pady=(20, 8))

        tk.Label(
            self,
            text="שמירת פרופיל Chrome וזהות Chrome Remote Desktop
בהצפנה, ולאחר מכן סיום מסודר של ה-Workflow.",
            bg=BG, fg="#3d4852", font=("Segoe UI", 10), justify="center"
        ).pack(pady=5)

        self.button = tk.Button(
            self, text="שמור הכול וסיים את ה-Workflow",
            command=self.request_save, bg=GREEN, fg="white",
            activebackground="#125b3b", activeforeground="white",
            font=("Segoe UI", 11, "bold"), relief="flat",
            padx=18, pady=11, cursor="hand2"
        )
        self.button.pack(pady=(16, 10))

        self.status = tk.Label(
            self, text="מוכן. סביבת העבודה פעילה.", bg=BG,
            fg="#3d4852", font=("Segoe UI", 9), wraplength=420
        )
        self.status.pack(pady=4)
        self.after(1500, self.poll_status)

    def request_save(self):
        if not messagebox.askyesno(
            "אישור שמירה וסיום",
            "לשמור את סביבת העבודה ולסיים את הריצה הנוכחית?"
        ):
            return
        try:
            REQUEST.write_text("save-and-exit", encoding="ascii")
            self.button.configure(state="disabled")
            self.status.configure(text="בקשת סיום נשלחה. ממתין לשמירה המוצפנת...")
        except OSError as exc:
            messagebox.showerror("שגיאה", f"לא ניתן לשלוח בקשת שמירה:\n{exc}")

    def poll_status(self):
        try:
            if STATUS.exists():
                message = STATUS.read_text(encoding="utf-8", errors="replace").strip()
                if message:
                    self.status.configure(text=message)
                    if message.startswith("SAVED:"):
                        self.status.configure(fg="#18734b")
                        self.button.configure(state="disabled")
                    elif message.startswith(("FAILED:", "PARTIAL:")):
                        self.status.configure(fg="#b42318")
                        self.button.configure(state="normal", text="נסה לשלוח בקשת שמירה שוב")
        except OSError:
            pass
        self.after(1500, self.poll_status)

if __name__ == "__main__":
    WorkspaceControl().mainloop()
