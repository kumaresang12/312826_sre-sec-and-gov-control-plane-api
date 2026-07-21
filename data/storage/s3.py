"""S3 implementation of StorageAdapter for streaming zip file operations."""
import io
import logging
import zipfile
from typing import Dict, Any
import boto3
from botocore.config import Config
from botocore.exceptions import ClientError, NoCredentialsError
from data.storageAdapter import StorageAdapter

logger = logging.getLogger(__name__)


def _sanitize_zip_path(file_path: str) -> str:
    """
    Sanitize a zip entry path to prevent path traversal and zip-slip attacks.
    Rejects absolute paths, '..' segments, UNC paths, and empty components.
    Raises ValueError if the path is invalid or unsafe.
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
    """S3-backed storage adapter for streaming zip file operations."""
    
    def __init__(self, config: Dict[str, Any]):
        """
        Args:
            config: bucketName (required), region, accessKeyId, secretAccessKey, sessionToken.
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
            self.s3_client = boto3.client(
                "s3",
                **session_config,
                config=Config(signature_version="s3v4"),
            )
            logger.info(f"S3 client initialized for bucket: {self.bucket_name}")
        except NoCredentialsError:
            logger.error("AWS credentials not found")
            raise
        except Exception as e:
            logger.debug("Failed to initialize S3 client: %s", e)
            logger.error("Failed to initialize S3 client.")
            raise
    
    @property
    def streaming(self) -> bool:
        return True
    
    def zipUpload(self, *args, **kwargs) -> str:
        raise NotImplementedError("zipUpload is not implemented for S3 streaming adapter")
    
    def zipDownload(self, *args, **kwargs) -> bytes:
        raise NotImplementedError("zipDownload is not implemented for S3 streaming adapter")
    
    def _get_zip_key(self, pack_id: str) -> str:
        """Returns the S3 key for a given pack_id."""
        return f"evidence-pack-{pack_id}.zip"
    

    
    def _zip_exists(self, zip_key: str) -> bool:
        """Returns True if the zip file exists in S3."""
        try:
            self.s3_client.head_object(Bucket=self.bucket_name, Key=zip_key)
            return True
        except ClientError as e:
            if e.response['Error']['Code'] == '404':
                return False
            raise
    
    def _download_zip(self, zip_key: str) -> io.BytesIO:
        """Download a zip file from S3 into an in-memory buffer."""
        try:
            response = self.s3_client.get_object(Bucket=self.bucket_name, Key=zip_key)
            zip_buffer = io.BytesIO(response['Body'].read())
            logger.info(f"Downloaded zip file: {zip_key}")
            return zip_buffer
        except ClientError as e:
            logger.debug("Failed to download zip file: %s", e)
            logger.error("Failed to download zip file.")
            raise
    
    def _upload_zip(self, zip_key: str, zip_buffer: io.BytesIO) -> None:
        """Upload an in-memory zip buffer to S3."""
        try:
            zip_buffer.seek(0)
            # Use the buffer directly instead of getvalue() to avoid extra memory copy
            self.s3_client.put_object(
                Bucket=self.bucket_name,
                Key=zip_key,
                Body=zip_buffer,
                ContentType='application/zip',
                ChecksumAlgorithm='SHA256'
            )
            logger.info(f"Uploaded zip file: {zip_key}")
        except ClientError as e:
            logger.debug("Failed to upload zip file: %s", e)
            logger.error("Failed to upload zip file.")
            raise
    
    def _create_new_zip(
        self,
        file_path: str,
        file_content: bytes
    ) -> io.BytesIO:
        """Create a new in-memory zip containing a single file."""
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
        Append a file to an existing zip. Skips (with a warning) if file already exists.
        Returns: (zip buffer, was_modified)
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
        Upload a file into a zip archive in S3, creating it if it doesn't exist.
        Existing files are not overwritten.
        Example: zipUploadStreaming("abc-123", "control-AC-01/audit.json", b'{...}')
        Returns: S3 URL of the zip (e.g. s3://bucket/evidence-pack-abc-123.zip).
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
            logger.debug("Failed to upload file to zip: %s", e)
            logger.error("Failed to upload file to zip.")
            raise
    
    def listFilesInZip(self, pack_id: str) -> list:
        """
        Return a list of all file paths in the zip archive.
        Example: listFilesInZip("abc-123") -> ['control-AC-01/audit.json', ...]
        Raises FileNotFoundError if the zip does not exist.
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
            logger.debug("Failed to list files in zip: %s", e)
            logger.error("Failed to list files in zip.")
            raise
    
    def zipDownloadStreaming(
        self,
        pack_id: str,
        file_path: str
    ) -> bytes:
        """
        Extract and return a single file from the zip archive in S3 (in-memory).

        Example: zipDownloadStreaming("abc-123", "control-AC-01/audit.json") -> bytes

        Raises FileNotFoundError if the zip or file does not exist.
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
            logger.debug("Failed to download file '%s' from zip '%s': %s", file_path, zip_key, e)
            logger.error("Failed to download file from zip.")
            raise
    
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
        Example: get_presigned_url("s3://my-bucket/evidence-pack-abc-123.zip")
                 -> "https://..."
        """
        logger.debug(f"Generating presigned URL for: {s3_url}")
        if not s3_url:
            raise ValueError("s3_url is required")

        # Parse key from s3://bucket/key
        if not s3_url.startswith("s3://"):
            raise ValueError(f"Invalid S3 URL format, expected s3://bucket/key: {s3_url}")
        zip_key = s3_url.split("/", 3)[-1]

        if not self._zip_exists(zip_key):
            raise FileNotFoundError(f"Evidence pack not found in S3: {zip_key}")

        presigned_url = self.s3_client.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket_name, "Key": zip_key},
            ExpiresIn=expires_in,
        )

        logger.info(f"Generated presigned URL for {s3_url} (key: {zip_key})")
        return presigned_url
