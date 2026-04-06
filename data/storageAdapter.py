"""Abstract base class for storage adapters (S3, Azure Blob, etc.)."""
from abc import ABC, abstractmethod

class StorageAdapter(ABC):
    """Defines the contract for streaming zip file uploads and downloads."""
    
    @property
    @abstractmethod
    def streaming(self) -> bool:
        """Returns True if streaming is supported."""
        pass
    
    @abstractmethod
    def zipUpload(self, *args, **kwargs) -> str:
        """Non-streaming zip upload. Not implemented for streaming adapters."""
        raise NotImplementedError("zipUpload is not implemented for streaming adapters")
    
    @abstractmethod
    def zipUploadStreaming(
        self,
        pack_id: str,
        file_path: str,
        file_content: bytes
    ) -> str:
        """
        Upload a file into a zip archive, creating it if it doesn't exist.
        Example: zipUploadStreaming("abc-123", "control-AC-01/audit.json", b'{...}')
        Returns: URL or path to the zip file.
        """
        pass
    
    @abstractmethod
    def zipDownload(self, *args, **kwargs) -> bytes:
        """Non-streaming zip download. Not implemented for streaming adapters."""
        raise NotImplementedError("zipDownload is not implemented for streaming adapters")
    
    @abstractmethod
    def zipDownloadStreaming(
        self,
        pack_id: str,
        file_path: str
    ) -> bytes:
        """
        Extract and return a single file from a zip archive.
        Raises FileNotFoundError if the zip or file does not exist.
        """
        pass

    @abstractmethod
    def get_presigned_url(
        self,
        s3_url: str,
        expires_in: int = 3600
    ) -> str:
        """
        Generate a presigned download URL for the pack archive.
        Accepts the S3 URI (e.g. s3://bucket/evidence-pack-abc-123.zip) directly.
        Returns the presigned URL string.
        Raises FileNotFoundError if the archive does not exist.
        """
        pass
