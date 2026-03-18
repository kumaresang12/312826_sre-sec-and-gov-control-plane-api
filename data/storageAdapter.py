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
        control_set_name: str,
        control_id: str,
        file_name: str,
        file_content: bytes
    ) -> str:
        """
        Upload a file to a zip archive using streaming.
        
        This method either creates a new zip file or appends to an existing one.
        Supports PDF (compliance reports), CSV (audit log exports), and JSON (GRC integration).
        The zip structure follows: evidence-pack-{pack_id}.zip containing
        folders named: control-set-{control_set_name}_control-id-{control_id}/
        
        Args:
            pack_id: Unique identifier for the evidence pack
            control_set_name: Name of the control set (e.g., "SOC", "PCI")
            control_id: Control identifier (e.g., "AC-01", "REC-02")
            file_name: Name of the file to add:
                      - "*.csv" for audit log exports
                      - "*.json" for machine-readable GRC integration
                      - "*.pdf" for customer-facing compliance reports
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
        control_set_name: str,
        control_id: str,
        file_name: str
    ) -> bytes:
        """
        Download a specific file from a zip archive using streaming.
        
        This method extracts and returns a single file from the zip without
        loading the entire archive into memory unnecessarily.
        Supports PDF, CSV, and JSON formats.
        
        Args:
            pack_id: Unique identifier for the evidence pack
            control_set_name: Name of the control set (e.g., "SOC", "PCI")
            control_id: Control identifier (e.g., "AC-01", "REC-02")
            file_name: Name of the file to extract (CSV, JSON, or PDF)
            
        Returns:
            bytes: Binary content of the requested file
            
        Raises:
            FileNotFoundError: If the file does not exist in the zip
            Exception: If download fails
        """
        pass
