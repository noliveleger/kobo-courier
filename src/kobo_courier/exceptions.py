class CourierError(Exception):
    """
    Base class of the errors whose message is meant to be shown to the user.
    """


class AccountError(CourierError):
    pass


class MissingTokenError(AccountError):
    """
    The API token of an account is not saved, so the user has to give it.
    """


class ApiError(CourierError):

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code
        # The server has a part of the submission, or may have
        self.is_partial = False


class AuthenticationError(ApiError):
    pass


class CancelledError(CourierError):
    """
    The user stopped an operation, or closed a question instead of answering it.
    """


class ConfidentialityError(CourierError):
    """
    Encrypted data would be readable on the server that receives them.
    """


class DecryptionError(CourierError):
    pass


class KeyChangedError(CourierError):
    """
    The form of a project that used a registered key is now encrypted with another
    key, or not at all.
    """

    def __init__(
        self,
        message: str,
        asset_uid: str,
        previous_key_names: list[str],
        is_encrypted: bool,
    ):
        super().__init__(message)
        self.asset_uid = asset_uid
        self.previous_key_names = previous_key_names
        self.is_encrypted = is_encrypted


class KeyStoreError(CourierError):
    pass


class KeyMismatchError(KeyStoreError):
    """
    The private key and the public key are not a pair.
    """


class MissingKeyFileError(KeyStoreError):
    """
    The file of a private key is not where it was.
    """


class PassphraseError(KeyStoreError):
    """
    The passphrase of a private key is missing or wrong.
    """


class ProjectNotPulledError(CourierError):
    pass


class StopError(ApiError):
    """
    The server is not able to go on, or does not want to: sending it anything else
    would be useless, or make it worse.

    It has no status code, so it is never mistaken for an error about one submission.
    """


class SubmissionError(CourierError):
    """
    A submission cannot be sent. The others can.
    """


class ServerFailureError(SubmissionError):
    """
    The server failed on a submission, which may not be the reason.
    """


class WrongKeyError(DecryptionError):
    """
    The private key does not match the one that the submission was encrypted for.
    """


class XlsFormError(CourierError):
    pass
