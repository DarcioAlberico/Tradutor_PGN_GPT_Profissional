"""Identify native Text undo groups without comparing their text contents.

Tk 8.6 exposes no undo position. This command proxy owns the separators while
Tk retains the text, inverse commands and redo stack. Consecutive insertions
or deletions stay grouped; explicit separators and whole-text edits retain
their normal boundaries.
"""


import tkinter as tk

# Tk's own bindings use widget errors as answers: Ctrl+C runs
# `catch {$w get sel.first sel.last}` to learn whether anything is selected.
# tkinter ends `mainloop` when a Python command raises, even under that `catch`,
# so the Python side answers with the error and this procedure raises it in Tcl.
_WIDGET_PROCEDURE = """
lassign [{%s} {*}$args] failed answer
if {$failed} {return -code error $answer}
return $answer
"""


class TextUndoHistory:
    def __init__(self, text):
        self.text = text
        self.tk = text.tk
        self.original = text._w + "_undo_original"
        self.proxy = text._w + "_undo_proxy"
        self.undo = []
        self.redo = []
        self.boundary = True
        self.mode = None
        self.automatic = self.tk.getboolean(text.cget("autoseparators"))
        self.replaying = False
        self.allow_action = None
        self.tk.call("rename", text._w, self.original)
        self.tk.createcommand(self.proxy, self._answer)
        self.tk.call("proc", text._w, "args", _WIDGET_PROCEDURE % self.proxy)
        self.tk.call(self.original, "configure", "-autoseparators", False)
        text.bind("<Destroy>", self._destroy, add="+")

    @property
    def undo_token(self):
        return self.undo[-1] if self.undo else None

    @property
    def redo_token(self):
        return self.redo[-1] if self.redo else None

    def _destroy(self, event):
        if event.widget is self.text:
            self.tk.deletecommand(self.text._w)
            self.tk.deletecommand(self.proxy)
            self.allow_action = None
            self.text = self.tk = None

    def _has_deletion(self, indices):
        # The terminal newline is immutable, including in multi-range deletes.
        for index in range(0, len(indices), 2):
            start = indices[index]
            end = indices[index + 1] if index + 1 < len(indices) else f"{start} + 1 chars"
            if self.tk.call(self.original, "compare", end, ">", "end-1c"):
                end = "end-1c"
            if self.tk.call(self.original, "compare", start, "<", end):
                return True
        return False

    def _answer(self, *args):
        """`(failed, answer)` of a widget command, for `_WIDGET_PROCEDURE`."""
        try:
            return False, self._command(*args)
        except tk.TclError as error:
            return True, str(error)

    def _command(self, *args):
        if self.replaying:
            return self.tk.call(self.original, *args)
        command = args[0]
        if command == "cget" and args[1] == "-autoseparators":
            return int(self.automatic)
        if command in {"configure", "config"}:
            args = self._track_autoseparators(args)
        if command == "edit":
            if args[1] in {"undo", "redo"}:
                return self._replay(args)
            self._mark_edit_boundary(args[1])
        if not self._records_edit(command, args):
            return self.tk.call(self.original, *args)
        return self._record(command, args)

    def _track_autoseparators(self, args):
        # The native widget keeps -autoseparators off; the request is honored here.
        if "-autoseparators" not in args[1:]:
            return args
        index = args.index("-autoseparators")
        if index + 1 < len(args):
            self.automatic = self.tk.getboolean(args[index + 1])
            args = (*args[:index + 1], False, *args[index + 2:])
        return args

    def _replay(self, args):
        action = args[1]
        token = self.undo_token if action == "undo" else self.redo_token
        if self.allow_action is not None and not self.allow_action(action, token):
            return ""
        self.replaying = True
        try:
            result = self.tk.call(self.original, *args)
        finally:
            self.replaying = False
        source, target = (self.undo, self.redo) if action == "undo" else (self.redo, self.undo)
        if source:
            target.append(source.pop())
        self.boundary, self.mode = True, None
        return result

    def _mark_edit_boundary(self, action):
        if action in {"separator", "reset"}:
            self.boundary, self.mode = True, None
            if action == "reset":
                self.undo.clear()
                self.redo.clear()

    def _records_edit(self, command, args):
        if command not in {"insert", "delete", "replace"}:
            return False
        if self.tk.call(self.original, "cget", "-state") == "disabled":
            return False
        if command == "insert":
            return any(args[index] for index in range(2, len(args), 2))
        if command == "delete":
            return self._has_deletion(args[1:])
        return bool(args[3]) or self._has_deletion(args[1:3])

    def _record(self, command, args):
        boundary = self.boundary or (self.automatic and self.mode != command) or command == "replace"
        if boundary:
            self.tk.call(self.original, "edit", "separator")
        result = self.tk.call(self.original, *args)
        if boundary:
            self.undo.append(object())
        self.redo.clear()
        self.boundary = command == "replace"
        self.mode = command
        return result
