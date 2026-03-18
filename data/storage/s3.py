"""
S3 Storage Adapter Implementation

This module provides an S3-based implementation of the StorageAdapter interface
for streaming zip file operations.
"""
import io
import logging
import zipfile
from typing import Optional, Dict, Any
import boto3
from botocore.exceptions import ClientError, NoCredentialsError
from data.storageAdapter import StorageAdapter

logger = logging.getLogger(__name__)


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
        if access_key and secret_key:
            session_config["aws_access_key_id"] = access_key
            session_config["aws_secret_access_key"] = secret_key
        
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
    
    def _get_folder_path(self, control_set_name: str, control_id: str) -> str:
        """
        Generate the folder path within the zip file.
        
        Args:
            control_set_name: Name of the control set (e.g., "SOC", "PCI")
            control_id: Control identifier (e.g., "AC-01")
            
        Returns:
            str: Folder path within the zip
        """
        return f"control-set-{control_set_name}_control-id-{control_id}/"
    
    def _get_file_path_in_zip(
        self,
        control_set_name: str,
        control_id: str,
        file_name: str
    ) -> str:
        """
        Generate the full path for a file within the zip.
        
        Args:
            control_set_name: Name of the control set
            control_id: Control identifier
            file_name: Name of the file
            
        Returns:
            str: Full path of the file within the zip
        """
        folder = self._get_folder_path(control_set_name, control_id)
        return f"{folder}{file_name}"
    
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
            self.s3_client.put_object(
                Bucket=self.bucket_name,
                Key=zip_key,
                Body=zip_buffer.getvalue(),
                ContentType='application/zip'
            )
            logger.info(f"Uploaded zip file: {zip_key}")
        except ClientError as e:
            logger.error(f"Failed to upload zip file {zip_key}: {str(e)}")
            raise
    
    def _create_new_zip(
        self,
        control_set_name: str,
        control_id: str,
        file_name: str,
        file_content: bytes
    ) -> io.BytesIO:
        """
        Create a new zip file with a single file.
        
        Args:
            control_set_name: Name of the control set
            control_id: Control identifier
            file_name: Name of the file to add
            file_content: Binary content of the file
            
        Returns:
            io.BytesIO: Buffer containing the new zip file
        """
        zip_buffer = io.BytesIO()
        with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zip_file:
            file_path = self._get_file_path_in_zip(control_set_name, control_id, file_name)
            zip_file.writestr(file_path, file_content)
            logger.info(f"Created new zip with file: {file_path}")
        return zip_buffer
    
    def _add_file_to_zip(
        self,
        existing_zip_buffer: io.BytesIO,
        control_set_name: str,
        control_id: str,
        file_name: str,
        file_content: bytes
    ) -> io.BytesIO:
        """
        Add a file to an existing zip file.
        
        Args:
            existing_zip_buffer: Buffer containing the existing zip
            control_set_name: Name of the control set
            control_id: Control identifier
            file_name: Name of the file to add
            file_content: Binary content of the file
            
        Returns:
            io.BytesIO: Buffer containing the updated zip file
        """
        # Create a new zip buffer for the output
        new_zip_buffer = io.BytesIO()
        
        # Read existing zip and copy all files to new zip
        existing_zip_buffer.seek(0)
        with zipfile.ZipFile(existing_zip_buffer, 'r') as existing_zip:
            with zipfile.ZipFile(new_zip_buffer, 'w', zipfile.ZIP_DEFLATED) as new_zip:
                # Copy all existing files
                for item in existing_zip.namelist():
                    data = existing_zip.read(item)
                    new_zip.writestr(item, data)
                
                # Add the new file
                file_path = self._get_file_path_in_zip(control_set_name, control_id, file_name)
                new_zip.writestr(file_path, file_content)
                logger.info(f"Added file to zip: {file_path}")
        
        return new_zip_buffer
    
    def zipUploadStreaming(
        self,
        pack_id: str,
        control_set_name: str,
        control_id: str,
        file_name: str,
        file_content: bytes
    ) -> str:
        """
        Upload a file to a zip archive in S3 using streaming.
        
        This method either creates a new zip file or appends to an existing one.
        Generates exportable representations in multiple formats:
        - PDF: Customer-facing compliance reports
        - CSV: Audit log exports
        - JSON: Machine-readable integration with external GRC tools
        
        The implementation downloads the existing zip (if any), adds the new file,
        and re-uploads the modified zip.
        
        Examples:
            # CSV audit log export
            storage.zipUploadStreaming(..., file_name="audit_events.csv", 
                                      file_content=b"timestamp,user,action\n...")
            
            # JSON for GRC tool integration
            storage.zipUploadStreaming(..., file_name="evidence_config.json", 
                                      file_content=b'{"type": "audit_event"}')
            
            # PDF compliance report
            storage.zipUploadStreaming(..., file_name="compliance_report.pdf", 
                                      file_content=pdf_bytes)
        
        Args:
            pack_id: Unique identifier for the evidence pack
            control_set_name: Name of the control set (e.g., "SOC", "PCI")
            control_id: Control identifier (e.g., "AC-01", "REC-02")
            file_name: Name of the file to add (*.csv, *.json, or *.pdf)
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
        if not control_set_name:
            raise ValueError("control_set_name is required")
        if not control_id:
            raise ValueError("control_id is required")
        if not file_name:
            raise ValueError("file_name is required")
        if not isinstance(file_content, bytes):
            raise ValueError("file_content must be bytes")
        
        zip_key = self._get_zip_key(pack_id)
        
        try:
            # Check if zip already exists
            if self._zip_exists(zip_key):
                logger.info(f"Zip file exists, appending to: {zip_key}")
                existing_zip = self._download_zip(zip_key)
                zip_buffer = self._add_file_to_zip(
                    existing_zip,
                    control_set_name,
                    control_id,
                    file_name,
                    file_content
                )
            else:
                logger.info(f"Creating new zip file: {zip_key}")
                zip_buffer = self._create_new_zip(
                    control_set_name,
                    control_id,
                    file_name,
                    file_content
                )
            
            # Upload the zip file
            self._upload_zip(zip_key, zip_buffer)
            
            # Generate S3 URL
            s3_url = f"s3://{self.bucket_name}/{zip_key}"
            
            logger.info(f"Successfully uploaded file to zip: {s3_url}")
            return s3_url
            
        except Exception as e:
            logger.error(f"Failed to upload file to zip: {str(e)}")
            raise
    
    def zipDownloadStreaming(
        self,
        pack_id: str,
        control_set_name: str,
        control_id: str,
        file_name: str
    ) -> bytes:
        """
        Download a specific file from a zip archive in S3 using streaming.
        
        This method downloads the zip file and extracts only the requested file,
        keeping operations in memory to avoid disk I/O.
        Supports PDF, CSV, and JSON formats.
        
        Examples:
            # CSV audit log
            csv_bytes = storage.zipDownloadStreaming(..., file_name="audit_events.csv")
            csv_text = csv_bytes.decode('utf-8')
            
            # JSON GRC data
            json_bytes = storage.zipDownloadStreaming(..., file_name="evidence.json")
            data = json.loads(json_bytes.decode('utf-8'))
            
            # PDF compliance report
            pdf_bytes = storage.zipDownloadStreaming(..., file_name="report.pdf")
        
        Args:
            pack_id: Unique identifier for the evidence pack
            control_set_name: Name of the control set (e.g., "SOC", "PCI")
            control_id: Control identifier (e.g., "AC-01", "REC-02")
            file_name: Name of the file to extract (*.csv, *.json, or *.pdf)
            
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
        if not control_set_name:
            raise ValueError("control_set_name is required")
        if not control_id:
            raise ValueError("control_id is required")
        if not file_name:
            raise ValueError("file_name is required")
        
        zip_key = self._get_zip_key(pack_id)
        
        try:
            # Check if zip exists
            if not self._zip_exists(zip_key):
                raise FileNotFoundError(f"Zip file not found: {zip_key}")
            
            # Download the zip file
            zip_buffer = self._download_zip(zip_key)
            
            # Extract the requested file
            file_path = self._get_file_path_in_zip(control_set_name, control_id, file_name)
            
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
            logger.error(f"Failed to download file from zip: {str(e)}")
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
