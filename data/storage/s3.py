"""
S3 Storage Adapter Implementation

This module provides an S3-based implementation of the StorageAdapter interface
for streaming zip file operations.
"""
import io
import logging
import zipfile
from typing import Dict, Any
import boto3
from botocore.exceptions import ClientError, NoCredentialsError
from data.storageAdapter import StorageAdapter

logger = logging.getLogger(__name__)


def _sanitize_zip_path(file_path: str) -> str:
    """
    Sanitize and validate a file path for safe use in ZIP archives.
    
    This prevents path traversal and zip-slip attacks by:
    - Removing leading/trailing slashes and whitespace
    - Rejecting paths with '..' segments (path traversal)
    - Rejecting paths with '.' segments (current directory)
    - Rejecting absolute paths (drive letters, UNC paths, colons)
    - Normalizing path separators to forward slashes
    - Rejecting empty paths and empty path components
    
    Security: ZIP entry names are strings, but some unzip tools may interpret
    Windows-style absolute paths (e.g., "C:/file.txt", "//server/share") as
    filesystem paths, potentially extracting files outside the intended directory.
    
    Args:
        file_path: The file path to sanitize
        
    Returns:
        str: The sanitized path
        
    Raises:
        ValueError: If the path is invalid or unsafe
    """
    if not file_path or not file_path.strip():
        raise ValueError("file_path cannot be empty")
    
    # Remove leading/trailing whitespace
    path = file_path.strip()
    
    # Normalize path separators to forward slash BEFORE stripping slashes
    path = path.replace('\\', '/')
    
    # Remove leading/trailing slashes
    path = path.strip('/')
    
    if not path:
        raise ValueError("file_path cannot be empty after normalization")
    
    # Reject paths that could be interpreted as absolute on Windows
    # Check for drive letters (C:, D:, etc.) and colons in general
    if ':' in path:
        raise ValueError(f"Absolute paths with drive letters or colons are not allowed: {file_path}")
    
    # Check for UNC paths (//server/share)
    if path.startswith('//'):
        raise ValueError(f"UNC paths (//server/share) are not allowed: {file_path}")
    
    # Split path and check each component
    components = path.split('/')
    for component in components:
        if not component or component.strip() == '':
            raise ValueError(f"Empty path component in: {file_path}")
        if component == '..':
            raise ValueError(f"Path traversal (..) is not allowed: {file_path}")
        if component == '.':
            raise ValueError(f"Current directory (.) references are not allowed: {file_path}")
    
    return path


class S3StorageAdapter(StorageAdapter):
    """
    S3 implementation of the StorageAdapter interface.
    
    This adapter handles streaming zip file operations using AWS S3 as the
    storage backend. It supports creating and appending to zip files stored in S3.
    """
    
    def __init__(self, config: Dict[str, Any]):
        """
        Initialize the S3 storage adapter.
        
        Args:
            config: Configuration dictionary containing:
                - bucketName: S3 bucket name
                - region: AWS region
                - accessKeyId: AWS access key (optional if using IAM roles)
                - secretAccessKey: AWS secret key (optional if using IAM roles)
        """
        self.bucket_name = config.get("bucketName")
        self.region = config.get("region", "us-east-1")
        
        if not self.bucket_name:
            raise ValueError("S3 bucket name is required")
        
        # Initialize S3 client
        session_config = {
            "region_name": self.region
        }
        
        # Add credentials if provided
        access_key = config.get("accessKeyId")
        secret_key = config.get("secretAccessKey")
        session_token = config.get("sessionToken")
        
        if access_key and secret_key:
            session_config["aws_access_key_id"] = access_key
            session_config["aws_secret_access_key"] = secret_key
            if session_token:
                session_config["aws_session_token"] = session_token
        
        try:
            self.s3_client = boto3.client("s3", **session_config)
            logger.info(f"S3 client initialized for bucket: {self.bucket_name}")
        except NoCredentialsError:
            logger.error("AWS credentials not found")
            raise
        except Exception as e:
            logger.error(f"Failed to initialize S3 client: {str(e)}")
            raise
    
    @property
    def streaming(self) -> bool:
        """
        Returns True as this adapter supports streaming operations.
        """
        return True
    
    def zipUpload(self, *args, **kwargs) -> str:
        """
        Non-streaming zip upload is not implemented.
        
        Raises:
            NotImplementedError: This method is not supported
        """
        raise NotImplementedError("zipUpload is not implemented for S3 streaming adapter")
    
    def zipDownload(self, *args, **kwargs) -> bytes:
        """
        Non-streaming zip download is not implemented.
        
        Raises:
            NotImplementedError: This method is not supported
        """
        raise NotImplementedError("zipDownload is not implemented for S3 streaming adapter")
    
    def _get_zip_key(self, pack_id: str) -> str:
        """
        Generate the S3 key for a zip file.
        
        Args:
            pack_id: Evidence pack identifier
            
        Returns:
            str: S3 key for the zip file
        """
        return f"evidence-pack-{pack_id}.zip"
    

    
    def _zip_exists(self, zip_key: str) -> bool:
        """
        Check if a zip file exists in S3.
        
        Args:
            zip_key: S3 key of the zip file
            
        Returns:
            bool: True if the file exists, False otherwise
        """
        try:
            self.s3_client.head_object(Bucket=self.bucket_name, Key=zip_key)
            return True
        except ClientError as e:
            if e.response['Error']['Code'] == '404':
                return False
            raise
    
    def _download_zip(self, zip_key: str) -> io.BytesIO:
        """
        Download a zip file from S3 into memory.
        
        Args:
            zip_key: S3 key of the zip file
            
        Returns:
            io.BytesIO: In-memory buffer containing the zip file
            
        Raises:
            ClientError: If download fails
        """
        try:
            response = self.s3_client.get_object(Bucket=self.bucket_name, Key=zip_key)
            zip_buffer = io.BytesIO(response['Body'].read())
            logger.info(f"Downloaded zip file: {zip_key}")
            return zip_buffer
        except ClientError as e:
            logger.error(f"Failed to download zip file {zip_key}: {str(e)}")
            raise
    
    def _upload_zip(self, zip_key: str, zip_buffer: io.BytesIO) -> None:
        """
        Upload a zip file to S3 from memory.
        
        Args:
            zip_key: S3 key for the zip file
            zip_buffer: In-memory buffer containing the zip file
            
        Raises:
            ClientError: If upload fails
        """
        try:
            zip_buffer.seek(0)
            # Use the buffer directly instead of getvalue() to avoid extra memory copy
            self.s3_client.put_object(
                Bucket=self.bucket_name,
                Key=zip_key,
                Body=zip_buffer,
                ContentType='application/zip'
            )
            logger.info(f"Uploaded zip file: {zip_key}")
        except ClientError as e:
            logger.error(f"Failed to upload zip file {zip_key}: {str(e)}")
            raise
    
    def _create_new_zip(
        self,
        file_path: str,
        file_content: bytes
    ) -> io.BytesIO:
        """
        Create a new zip file with a single file.
        
        Args:
            file_path: Full path of the file within the zip
            file_content: Binary content of the file
            
        Returns:
            io.BytesIO: Buffer containing the new zip file
        """
        zip_buffer = io.BytesIO()
        with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zip_file:
            zip_file.writestr(file_path, file_content)
            logger.info(f"Created new zip with file: {file_path}")
        return zip_buffer
    
    def _add_file_to_zip(
        self,
        existing_zip_buffer: io.BytesIO,
        file_path: str,
        file_content: bytes
    ) -> tuple[io.BytesIO, bool]:
        """
        Add a file to an existing zip file.
        
        If the file already exists, it will NOT be replaced. The original zip
        is returned unchanged and a warning is logged.
        
        Args:
            existing_zip_buffer: Buffer containing the existing zip
            file_path: Full path of the file within the zip
            file_content: Binary content of the file
            
        Returns:
            tuple: (Buffer containing the zip file, whether file was added)
        """
        # Create a new zip buffer for the output
        new_zip_buffer = io.BytesIO()
        
        # Read existing zip and copy all files to new zip
        existing_zip_buffer.seek(0)
        with zipfile.ZipFile(existing_zip_buffer, 'r') as existing_zip:
            existing_files = existing_zip.namelist()
            
            # Check if file already exists during the read
            if file_path in existing_files:
                logger.warning(
                    f"File already exists in zip, skipping upload: {file_path}"
                )
                return existing_zip_buffer, False
            
            # File doesn't exist, create new zip with all files + new file
            with zipfile.ZipFile(new_zip_buffer, 'w', zipfile.ZIP_DEFLATED) as new_zip:
                # Copy all existing files
                for item in existing_files:
                    data = existing_zip.read(item)
                    new_zip.writestr(item, data)
                
                # Add the new file
                new_zip.writestr(file_path, file_content)
                logger.info(f"Added new file to zip: {file_path}")
        
        return new_zip_buffer, True
    
    def zipUploadStreaming(
        self,
        pack_id: str,
        file_path: str,
        file_content: bytes
    ) -> str:
        """
        Upload a file to a zip archive in S3 using streaming.
        
        This method either creates a new zip file or appends to an existing one.
        The caller specifies the complete file path within the zip, providing
        flexibility in organizing the evidence pack structure.
        
        If a file with the same path already exists, it will NOT be overwritten.
        A warning will be logged and the existing zip will remain unchanged.
        
        Examples:
            # Evidence with custom structure
            storage.zipUploadStreaming(
                pack_id="abc-123",
                file_path="control-REC-01/audit_events.json",
                file_content=b'{"timestamp": "2026-03-19", ...}'
            )
            
            # Nested directory structure
            storage.zipUploadStreaming(
                pack_id="abc-123",
                file_path="controls/AC-01/evidence/test_result.json",
                file_content=b'{"test": "passed"}'
            )
            
            # Simple flat structure
            storage.zipUploadStreaming(
                pack_id="abc-123",
                file_path="compliance_report.pdf",
                file_content=pdf_bytes
            )
        
        Args:
            pack_id: Unique identifier for the evidence pack
            file_path: Full path of the file within the zip (e.g., "control-AC-01/audit.json")
            file_content: Binary content of the file
            
        Returns:
            str: S3 URL of the uploaded zip file
            
        Raises:
            ValueError: If any required parameter is missing or invalid
            ClientError: If S3 operation fails
        """
        # Validate inputs
        if not pack_id:
            raise ValueError("pack_id is required")
        if not file_path:
            raise ValueError("file_path is required")
        if not isinstance(file_content, bytes):
            raise ValueError("file_content must be bytes")
        
        # Sanitize and validate file path for security
        file_path = _sanitize_zip_path(file_path)
        
        zip_key = self._get_zip_key(pack_id)
        
        try:
            # Check if zip already exists
            if self._zip_exists(zip_key):
                logger.info(f"Zip file exists, adding/updating file: {zip_key}")
                existing_zip = self._download_zip(zip_key)
                
                zip_buffer, modified = self._add_file_to_zip(
                    existing_zip,
                    file_path,
                    file_content
                )
                
                # Upload modified zip
                if modified:
                    self._upload_zip(zip_key, zip_buffer)
            else:
                logger.info(f"Creating new zip file: {zip_key}")
                zip_buffer = self._create_new_zip(
                    file_path,
                    file_content
                )
                # Upload the new zip file
                self._upload_zip(zip_key, zip_buffer)
            
            # Generate S3 URL
            s3_url = f"s3://{self.bucket_name}/{zip_key}"
            
            logger.info(f"Successfully processed file for zip: {s3_url} (path: {file_path})")
            return s3_url
            
        except Exception as e:
            logger.error(f"Failed to upload file '{file_path}' to zip: {str(e)}")
            raise
    
    def listFilesInZip(self, pack_id: str) -> list:
        """
        List all files in a zip archive.
        
        This method downloads the zip and returns a list of all file paths
        contained within it, keeping operations in memory.
        
        Example:
            files = storage.listFilesInZip(pack_id="abc-123")
            # Returns: ['control-AC-01/audit.json', 'control-AC-01/test.json', ...]
            
            # Then download specific files
            for file_path in files:
                content = storage.zipDownloadStreaming(pack_id="abc-123", file_path=file_path)
        
        Args:
            pack_id: Unique identifier for the evidence pack
            
        Returns:
            list: List of file paths in the zip
            
        Raises:
            FileNotFoundError: If the zip does not exist
            ClientError: If S3 operation fails
        """
        # Validate inputs
        if not pack_id:
            raise ValueError("pack_id is required")
        
        zip_key = self._get_zip_key(pack_id)
        
        try:
            # Check if zip exists
            if not self._zip_exists(zip_key):
                raise FileNotFoundError(f"Zip file not found: {zip_key}")
            
            # Download the zip file
            zip_buffer = self._download_zip(zip_key)
            
            # List all files
            zip_buffer.seek(0)
            with zipfile.ZipFile(zip_buffer, 'r') as zip_file:
                file_list = zip_file.namelist()
                logger.info(f"Listed {len(file_list)} files in zip: {zip_key}")
                return file_list
                
        except FileNotFoundError:
            raise
        except Exception as e:
            logger.error(f"Failed to list files in zip: {str(e)}")
            raise
    
    def zipDownloadStreaming(
        self,
        pack_id: str,
        file_path: str
    ) -> bytes:
        """
        Download a specific file from a zip archive in S3.
        
        This method downloads the entire zip file into memory, then extracts
        the requested file. All operations are performed in-memory to avoid disk I/O.
        
        Examples:
            # Download evidence file
            json_bytes = storage.zipDownloadStreaming(
                pack_id="abc-123",
                file_path="control-REC-01/audit_events.json"
            )
            data = json.loads(json_bytes.decode('utf-8'))
            
            # Download nested file
            pdf_bytes = storage.zipDownloadStreaming(
                pack_id="abc-123",
                file_path="controls/AC-01/evidence/report.pdf"
            )
        
        Args:
            pack_id: Unique identifier for the evidence pack
            file_path: Full path of the file within the zip
            
        Returns:
            bytes: Binary content of the requested file
            
        Raises:
            ValueError: If any required parameter is missing
            FileNotFoundError: If the zip or file does not exist
            ClientError: If S3 operation fails
        """
        # Validate inputs
        if not pack_id:
            raise ValueError("pack_id is required")
        if not file_path:
            raise ValueError("file_path is required")
        
        # Sanitize and validate file path for security
        file_path = _sanitize_zip_path(file_path)
        
        zip_key = self._get_zip_key(pack_id)
        
        try:
            # Check if zip exists
            if not self._zip_exists(zip_key):
                raise FileNotFoundError(f"Zip file not found: {zip_key}")
            
            # Download the zip file
            zip_buffer = self._download_zip(zip_key)
            
            # Extract the requested file
            zip_buffer.seek(0)
            with zipfile.ZipFile(zip_buffer, 'r') as zip_file:
                if file_path not in zip_file.namelist():
                    raise FileNotFoundError(
                        f"File not found in zip: {file_path}"
                    )
                
                file_content = zip_file.read(file_path)
                logger.info(f"Successfully extracted file from zip: {file_path}")
                return file_content
                
        except FileNotFoundError:
            raise
        except Exception as e:
            logger.error(f"Failed to download file '{file_path}' from zip: {str(e)}")
            raise
    
    def get_s3_url(self, pack_id: str) -> str:
        """
        Get the S3 URL for a given pack ID.
        
        Args:
            pack_id: Evidence pack identifier
            
        Returns:
            str: S3 URL of the zip file
        """
        zip_key = self._get_zip_key(pack_id)
        return f"s3://{self.bucket_name}/{zip_key}"
