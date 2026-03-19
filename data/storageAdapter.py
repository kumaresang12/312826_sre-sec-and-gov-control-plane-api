"""
Storage Adapter Interface

This module defines the abstract base class for storage adapters that handle
evidence pack zip file operations with streaming support.

The adapter pattern allows for different storage backend implementations
(S3, Azure Blob, GCS, etc.) while maintaining a consistent interface.
"""
from abc import ABC, abstractmethod
from typing import Optional


class StorageAdapter(ABC):
    """
    Abstract base class for storage adapters handling zip file operations.
    
    This interface defines the contract for streaming zip file uploads and downloads
    to/from various storage backends.
    """
    
    @property
    @abstractmethod
    def streaming(self) -> bool:
        """
        Indicates whether this adapter supports streaming operations.
        
        Returns:
            bool: True if streaming is supported, False otherwise
        """
        pass
    
    @abstractmethod
    def zipUpload(self, *args, **kwargs) -> str:
        """
        Non-streaming zip upload (not implemented for streaming adapters).
        
        Raises:
            NotImplementedError: This method is not implemented for streaming adapters
        """
        raise NotImplementedError("zipUpload is not implemented for streaming adapters")
    
    @abstractmethod
    def zipUploadStreaming(
        self,
        pack_id: str,
        file_path: str,
        file_content: bytes
    ) -> str:
        """
        Upload a file to a zip archive using streaming.
        
        This method either creates a new zip file or appends to an existing one.
        The caller specifies the complete file path within the zip, providing
        full control over the directory structure.
        
        Args:
            pack_id: Unique identifier for the evidence pack
            file_path: Full path of the file within the zip (e.g., "control-AC-01/audit.json")
            file_content: Binary content of the file
            
        Returns:
            str: URL or path to the uploaded zip file
            
        Raises:
            Exception: If upload fails
        """
        pass
    
    @abstractmethod
    def zipDownload(self, *args, **kwargs) -> bytes:
        """
        Non-streaming zip download (not implemented for streaming adapters).
        
        Raises:
            NotImplementedError: This method is not implemented for streaming adapters
        """
        raise NotImplementedError("zipDownload is not implemented for streaming adapters")
    
    @abstractmethod
    def zipDownloadStreaming(
        self,
        pack_id: str,
        file_path: str
    ) -> bytes:
        """
        Download a specific file from a zip archive using streaming.
        
        This method extracts and returns a single file from the zip archive.
        Note: Current implementations download the entire zip file into memory
        before extracting the requested file.
        
        Args:
            pack_id: Unique identifier for the evidence pack
            file_path: Full path of the file within the zip
            
        Returns:
            bytes: Binary content of the requested file
            
        Raises:
            FileNotFoundError: If the file does not exist in the zip
            Exception: If download fails
        """
        pass
