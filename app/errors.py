class UserError(Exception):
    """可以直接显示给用户看的错误提示。"""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status
