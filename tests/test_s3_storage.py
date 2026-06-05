"""
Unit tests for S3StorageAdapter implementation.

Comprehensive test suite covering initialization, upload, download, error handling,
and edge cases to achieve 80%+ code coverage.
"""
import io
import zipfile
import pytest
from unittest.mock import Mock, patch, call
from botocore.config import Config
from botocore.exceptions import ClientError, NoCredentialsError
from data.storage.s3 import S3StorageAdapter, _sanitize_zip_path


class TestS3StorageAdapterInitialization:
    """Test suite for S3StorageAdapter initialization."""
    
    def test_initialization_with_minimal_config(self):
        """Test initialization with minimal required configuration."""
        config = {
            "bucketName": "test-bucket",
            "region": "us-east-1"
        }
        
        with patch('boto3.client') as mock_boto_client:
            adapter = S3StorageAdapter(config)
            
            assert adapter.bucket_name == "test-bucket"
            assert adapter.region == "us-east-1"
            assert adapter.streaming is True
            mock_boto_client.assert_called_once()
    
    def test_initialization_without_bucket_name_raises_error(self):
        """Test that initialization without bucket name raises ValueError."""
        config = {"region": "us-east-1"}
        
        with pytest.raises(ValueError, match="S3 bucket name is required"):
            S3StorageAdapter(config)
    
    def test_initialization_with_no_credentials_raises_error(self):
        """Test initialization failure when credentials are missing."""
        config = {
            "bucketName": "test-bucket",
            "region": "us-east-1"
        }
        
        with patch('boto3.client', side_effect=NoCredentialsError()):
            with pytest.raises(NoCredentialsError):
                S3StorageAdapter(config)
    
    def test_initialization_with_boto3_error(self):
        """Test initialization failure when boto3 client creation fails."""
        config = {
            "bucketName": "test-bucket",
            "region": "us-east-1"
        }
        
        with patch('boto3.client', side_effect=Exception("Connection error")):
            with pytest.raises(Exception, match="Connection error"):
                S3StorageAdapter(config)
    
    def test_initialization_uses_sigv4(self):
        """Test that the S3 client is initialized with SigV4 request signing."""
        config = {
            "bucketName": "test-bucket",
            "region": "us-east-1"
        }

        with patch('boto3.client') as mock_boto_client:
            S3StorageAdapter(config)

            _, kwargs = mock_boto_client.call_args
            client_config: Config = kwargs.get("config")
            assert client_config is not None, "config kwarg not passed to boto3.client"
            assert client_config.signature_version == "s3v4", (
                f"Expected signature_version 's3v4', got '{client_config.signature_version}'"
            )

    def test_streaming_property(self):
        """Test that streaming property returns True."""
        config = {"bucketName": "test-bucket"}
        
        with patch('boto3.client'):
            adapter = S3StorageAdapter(config)
            assert adapter.streaming is True


class TestS3StorageAdapterNotImplementedMethods:
    """Test suite for not implemented methods."""
    
    @pytest.fixture
    def adapter(self):
        """Create an S3StorageAdapter instance for testing."""
        config = {"bucketName": "test-bucket"}
        with patch('boto3.client'):
            return S3StorageAdapter(config)
    
    def test_zipUpload_not_implemented(self, adapter):
        """Test that zipUpload raises NotImplementedError."""
        with pytest.raises(NotImplementedError, match="zipUpload is not implemented"):
            adapter.zipUpload()
    
    def test_zipDownload_not_implemented(self, adapter):
        """Test that zipDownload raises NotImplementedError."""
        with pytest.raises(NotImplementedError, match="zipDownload is not implemented"):
            adapter.zipDownload()


class TestPathSanitization:
    """Test suite for path sanitization function."""
    
    def test_sanitize_valid_simple_path(self):
        """Test sanitizing a valid simple file path."""
        result = _sanitize_zip_path("control-AC-01/test.csv")
        assert result == "control-AC-01/test.csv"
    
    def test_sanitize_path_with_leading_slash(self):
        """Test sanitizing path with leading slash."""
        result = _sanitize_zip_path("/control-AC-01/test.csv")
        assert result == "control-AC-01/test.csv"
    
    def test_sanitize_path_with_trailing_slash(self):
        """Test sanitizing path with trailing slash."""
        result = _sanitize_zip_path("control-AC-01/test.csv/")
        assert result == "control-AC-01/test.csv"
    
    def test_sanitize_path_with_backslashes(self):
        """Test sanitizing path with Windows-style backslashes."""
        result = _sanitize_zip_path("control-AC-01\\test.csv")
        assert result == "control-AC-01/test.csv"
    
    def test_sanitize_path_with_whitespace(self):
        """Test sanitizing path with leading/trailing whitespace."""
        result = _sanitize_zip_path("  control-AC-01/test.csv  ")
        assert result == "control-AC-01/test.csv"
    
    def test_sanitize_rejects_empty_path(self):
        """Test that empty path raises ValueError."""
        with pytest.raises(ValueError, match="file_path cannot be empty"):
            _sanitize_zip_path("")
    
    def test_sanitize_rejects_whitespace_only_path(self):
        """Test that whitespace-only path raises ValueError."""
        with pytest.raises(ValueError, match="file_path cannot be empty"):
            _sanitize_zip_path("   ")
    
    def test_sanitize_rejects_path_traversal_dotdot(self):
        """Test that path with .. is rejected."""
        with pytest.raises(ValueError, match="Path traversal"):
            _sanitize_zip_path("control-AC-01/../secret.csv")
    
    def test_sanitize_rejects_path_with_dot_component(self):
        """Test that path with . component is rejected."""
        with pytest.raises(ValueError, match="Current directory"):
            _sanitize_zip_path("./control-AC-01/test.csv")
    
    def test_sanitize_rejects_empty_path_component(self):
        """Test that path with empty component (double slash) is rejected."""
        with pytest.raises(ValueError, match="Empty path component"):
            _sanitize_zip_path("control-AC-01//test.csv")
    
    def test_sanitize_nested_path(self):
        """Test sanitizing deeply nested path."""
        result = _sanitize_zip_path("controls/AC-01/evidence/reports/audit.json")
        assert result == "controls/AC-01/evidence/reports/audit.json"
    
    def test_sanitize_path_with_special_characters(self):
        """Test sanitizing path with special characters."""
        result = _sanitize_zip_path("control-AC-01/test-file_2024.csv")
        assert result == "control-AC-01/test-file_2024.csv"


class TestS3StorageAdapterHelperMethods:
    """Test suite for helper methods."""
    
    @pytest.fixture
    def adapter(self):
        """Create an S3StorageAdapter instance for testing."""
        config = {"bucketName": "test-bucket"}
        with patch('boto3.client'):
            return S3StorageAdapter(config)
    
    def test_get_zip_key(self, adapter):
        """Test zip key generation."""
        key = adapter._get_zip_key("pack123")
        assert key == "evidence-pack-pack123.zip"
    
    def test_zip_exists_returns_true(self, adapter):
        """Test that _zip_exists returns True when file exists."""
        adapter.s3_client.head_object = Mock()
        
        result = adapter._zip_exists("test.zip")
        assert result is True
        adapter.s3_client.head_object.assert_called_once_with(
            Bucket="test-bucket",
            Key="test.zip"
        )
    
    def test_zip_exists_returns_false_on_404(self, adapter):
        """Test that _zip_exists returns False when file doesn't exist."""
        error_response = {'Error': {'Code': '404'}}
        adapter.s3_client.head_object = Mock(
            side_effect=ClientError(error_response, 'head_object')
        )
        
        result = adapter._zip_exists("test.zip")
        assert result is False
    
    def test_zip_exists_raises_on_other_errors(self, adapter):
        """Test that _zip_exists raises exception on non-404 errors."""
        error_response = {'Error': {'Code': '500'}}
        adapter.s3_client.head_object = Mock(
            side_effect=ClientError(error_response, 'head_object')
        )
        
        with pytest.raises(ClientError):
            adapter._zip_exists("test.zip")
    
    def test_download_zip(self, adapter):
        """Test downloading a zip file from S3."""
        mock_response = {
            'Body': io.BytesIO(b'test zip content')
        }
        adapter.s3_client.get_object = Mock(return_value=mock_response)
        
        result = adapter._download_zip("test.zip")
        
        assert isinstance(result, io.BytesIO)
        assert result.getvalue() == b'test zip content'
        adapter.s3_client.get_object.assert_called_once_with(
            Bucket="test-bucket",
            Key="test.zip"
        )
    
    def test_download_zip_handles_errors(self, adapter):
        """Test that _download_zip handles S3 errors."""
        error_response = {'Error': {'Code': '500'}}
        adapter.s3_client.get_object = Mock(
            side_effect=ClientError(error_response, 'get_object')
        )
        
        with pytest.raises(ClientError):
            adapter._download_zip("test.zip")
    
    def test_upload_zip(self, adapter):
        """Test uploading a zip file to S3."""
        zip_buffer = io.BytesIO(b'test zip content')
        adapter.s3_client.put_object = Mock()
        
        adapter._upload_zip("test.zip", zip_buffer)
        
        adapter.s3_client.put_object.assert_called_once()
        call_args = adapter.s3_client.put_object.call_args[1]
        assert call_args['Bucket'] == "test-bucket"
        assert call_args['Key'] == "test.zip"
        assert call_args['ContentType'] == 'application/zip'
    
    def test_upload_zip_handles_errors(self, adapter):
        """Test that _upload_zip handles S3 errors."""
        zip_buffer = io.BytesIO(b'test zip content')
        error_response = {'Error': {'Code': '500'}}
        adapter.s3_client.put_object = Mock(
            side_effect=ClientError(error_response, 'put_object')
        )
        
        with pytest.raises(ClientError):
            adapter._upload_zip("test.zip", zip_buffer)
    
    def test_create_new_zip(self, adapter):
        """Test creating a new zip file with a single file."""
        file_content = b"test,data,here"
        file_path = "control-AC-01/test.csv"
        
        result = adapter._create_new_zip(file_path, file_content)
        
        assert isinstance(result, io.BytesIO)
        
        # Verify zip contents
        result.seek(0)
        with zipfile.ZipFile(result, 'r') as zf:
            files = zf.namelist()
            assert len(files) == 1
            assert file_path in files
            assert zf.read(files[0]) == file_content
    
    def test_add_file_to_zip(self, adapter):
        """Test adding a file to an existing zip."""
        # Create an existing zip with one file
        existing_zip = io.BytesIO()
        with zipfile.ZipFile(existing_zip, 'w') as zf:
            zf.writestr("control-AC-01/file1.csv", b"data1")
        
        # Add a new file
        new_file_content = b"data2"
        new_file_path = "control-REC-02/file2.csv"
        result, modified = adapter._add_file_to_zip(
            existing_zip,
            new_file_path,
            new_file_content
        )
        
        assert isinstance(result, io.BytesIO)
        assert modified is True
        
        # Verify zip contents
        result.seek(0)
        with zipfile.ZipFile(result, 'r') as zf:
            files = zf.namelist()
            assert len(files) == 2
            assert "control-AC-01/file1.csv" in files
            assert new_file_path in files
            assert zf.read("control-AC-01/file1.csv") == b"data1"
            assert zf.read(new_file_path) == new_file_content


class TestS3StorageAdapterZipUploadStreaming:
    """Test suite for zipUploadStreaming method."""
    
    @pytest.fixture
    def adapter(self):
        """Create an S3StorageAdapter instance for testing."""
        config = {"bucketName": "test-bucket", "region": "us-east-1"}
        with patch('boto3.client'):
            adapter = S3StorageAdapter(config)
            adapter.s3_client = Mock()
            return adapter
    
    def test_upload_first_file_creates_new_zip(self, adapter):
        """Test uploading the first file creates a new zip."""
        adapter._zip_exists = Mock(return_value=False)
        adapter._create_new_zip = Mock(return_value=io.BytesIO(b"new zip"))
        adapter._upload_zip = Mock()
        
        result = adapter.zipUploadStreaming(
            pack_id="pack123",
            file_path="control-AC-01/test.csv",
            file_content=b"test data"
        )
        
        assert result == "s3://test-bucket/evidence-pack-pack123.zip"
        adapter._zip_exists.assert_called_once()
        adapter._create_new_zip.assert_called_once_with(
            "control-AC-01/test.csv", b"test data"
        )
        adapter._upload_zip.assert_called_once()
    
    def test_upload_subsequent_file_appends_to_zip(self, adapter):
        """Test uploading subsequent files appends to existing zip."""
        existing_zip = io.BytesIO(b"existing zip")
        adapter._zip_exists = Mock(return_value=True)
        adapter._download_zip = Mock(return_value=existing_zip)
        adapter._add_file_to_zip = Mock(return_value=(io.BytesIO(b"updated zip"), True))
        adapter._upload_zip = Mock()
        
        result = adapter.zipUploadStreaming(
            pack_id="pack123",
            file_path="control-REC-02/test2.csv",
            file_content=b"test data 2"
        )
        
        assert result == "s3://test-bucket/evidence-pack-pack123.zip"
        adapter._zip_exists.assert_called_once()
        adapter._download_zip.assert_called_once()
        adapter._add_file_to_zip.assert_called_once_with(
            existing_zip, "control-REC-02/test2.csv", b"test data 2"
        )
        adapter._upload_zip.assert_called_once()
    
    def test_upload_validates_pack_id(self, adapter):
        """Test that upload validates pack_id parameter."""
        with pytest.raises(ValueError, match="pack_id is required"):
            adapter.zipUploadStreaming(
                pack_id="",
                file_path="control-AC-01/test.csv",
                file_content=b"test"
            )
    
    def test_upload_validates_file_path(self, adapter):
        """Test that upload validates file_path parameter."""
        with pytest.raises(ValueError, match="file_path is required"):
            adapter.zipUploadStreaming(
                pack_id="pack123",
                file_path="",
                file_content=b"test"
            )
    

    def test_upload_validates_file_content_type(self, adapter):
        """Test that upload validates file_content is bytes."""
        with pytest.raises(ValueError, match="file_content must be bytes"):
            adapter.zipUploadStreaming(
                pack_id="pack123",
                file_path="control-AC-01/test.csv",
                file_content="not bytes"
            )
    
    def test_upload_handles_s3_errors(self, adapter):
        """Test that upload handles S3 errors gracefully."""
        adapter._zip_exists = Mock(side_effect=Exception("S3 error"))
        
        with pytest.raises(Exception, match="S3 error"):
            adapter.zipUploadStreaming(
                pack_id="pack123",
                file_path="control-AC-01/test.csv",
                file_content=b"test"
            )


class TestS3StorageAdapterZipDownloadStreaming:
    """Test suite for zipDownloadStreaming method."""
    
    @pytest.fixture
    def adapter(self):
        """Create an S3StorageAdapter instance for testing."""
        config = {"bucketName": "test-bucket"}
        with patch('boto3.client'):
            adapter = S3StorageAdapter(config)
            adapter.s3_client = Mock()
            return adapter
    
    def test_download_file_success(self, adapter):
        """Test successful file download from zip."""
        # Create a zip with a file
        zip_buffer = io.BytesIO()
        with zipfile.ZipFile(zip_buffer, 'w') as zf:
            zf.writestr("control-AC-01/test.csv", b"file content")
        
        adapter._zip_exists = Mock(return_value=True)
        adapter._download_zip = Mock(return_value=zip_buffer)
        
        result = adapter.zipDownloadStreaming(
            pack_id="pack123",
            file_path="control-AC-01/test.csv"
        )
        
        assert result == b"file content"
        adapter._zip_exists.assert_called_once()
        adapter._download_zip.assert_called_once()
    
    def test_download_validates_pack_id(self, adapter):
        """Test that download validates pack_id parameter."""
        with pytest.raises(ValueError, match="pack_id is required"):
            adapter.zipDownloadStreaming(
                pack_id="",
                file_path="control-AC-01/test.csv"
            )
    
    def test_download_validates_file_path(self, adapter):
        """Test that download validates file_path parameter."""
        with pytest.raises(ValueError, match="file_path is required"):
            adapter.zipDownloadStreaming(
                pack_id="pack123",
                file_path=""
            )
    

    def test_download_raises_error_when_zip_not_found(self, adapter):
        """Test that download raises FileNotFoundError when zip doesn't exist."""
        adapter._zip_exists = Mock(return_value=False)
        
        with pytest.raises(FileNotFoundError, match="Zip file not found"):
            adapter.zipDownloadStreaming(
                pack_id="pack123",
                file_path="control-AC-01/test.csv"
            )
    
    def test_download_raises_error_when_file_not_in_zip(self, adapter):
        """Test that download raises FileNotFoundError when file not in zip."""
        # Create a zip without the requested file
        zip_buffer = io.BytesIO()
        with zipfile.ZipFile(zip_buffer, 'w') as zf:
            zf.writestr("control-OTHER/other.csv", b"other content")
        
        adapter._zip_exists = Mock(return_value=True)
        adapter._download_zip = Mock(return_value=zip_buffer)
        
        with pytest.raises(FileNotFoundError, match="File not found in zip"):
            adapter.zipDownloadStreaming(
                pack_id="pack123",
                file_path="control-AC-01/test.csv"
            )
    
    def test_download_handles_s3_errors(self, adapter):
        """Test that download handles S3 errors gracefully."""
        adapter._zip_exists = Mock(return_value=True)
        adapter._download_zip = Mock(side_effect=Exception("S3 error"))
        
        with pytest.raises(Exception, match="S3 error"):
            adapter.zipDownloadStreaming(
                pack_id="pack123",
                file_path="control-AC-01/test.csv"
            )


class TestS3StorageAdapterGetPresignedUrl:
    """Test suite for get_presigned_url method."""

    @pytest.fixture
    def adapter(self):
        """Create an S3StorageAdapter instance for testing."""
        config = {"bucketName": "test-bucket"}
        with patch('boto3.client'):
            adapter = S3StorageAdapter(config)
            adapter.s3_client = Mock()
            return adapter

    def test_returns_presigned_url(self, adapter):
        """Returns presigned URL when pack exists."""
        adapter.s3_client.head_object.return_value = {}
        adapter.s3_client.generate_presigned_url.return_value = "https://s3.example.com/presigned"

        url = adapter.get_presigned_url("s3://test-bucket/evidence-pack-pack123.zip")

        assert url == "https://s3.example.com/presigned"
        adapter.s3_client.generate_presigned_url.assert_called_once_with(
            "get_object",
            Params={"Bucket": "test-bucket", "Key": "evidence-pack-pack123.zip"},
            ExpiresIn=3600,
        )

    def test_custom_expires_in(self, adapter):
        """Passes custom expiry to generate_presigned_url."""
        adapter.s3_client.head_object.return_value = {}
        adapter.s3_client.generate_presigned_url.return_value = "https://s3.example.com/presigned"

        adapter.get_presigned_url("s3://test-bucket/evidence-pack-pack123.zip", expires_in=7200)

        adapter.s3_client.generate_presigned_url.assert_called_once_with(
            "get_object",
            Params={"Bucket": "test-bucket", "Key": "evidence-pack-pack123.zip"},
            ExpiresIn=7200,
        )

    def test_raises_file_not_found_when_pack_missing(self, adapter):
        """Raises FileNotFoundError when the zip does not exist in S3."""
        from botocore.exceptions import ClientError
        adapter.s3_client.head_object.side_effect = ClientError(
            {"Error": {"Code": "404", "Message": "Not Found"}}, "HeadObject"
        )

        with pytest.raises(FileNotFoundError):
            adapter.get_presigned_url("s3://test-bucket/evidence-pack-missing-pack.zip")

    def test_raises_value_error_for_empty_s3_url(self, adapter):
        """Raises ValueError when s3_url is empty."""
        with pytest.raises(ValueError, match="s3_url is required"):
            adapter.get_presigned_url("")


class TestS3StorageAdapterIntegration:
    """Integration tests for complete workflows."""
    
    @pytest.fixture
    def adapter(self):
        """Create an S3StorageAdapter instance for testing."""
        config = {"bucketName": "test-bucket"}
        with patch('boto3.client'):
            adapter = S3StorageAdapter(config)
            adapter.s3_client = Mock()
            return adapter
    
    def test_complete_upload_download_workflow(self, adapter):
        """Test complete workflow: upload multiple files then download."""
        # Mock S3 operations to work with actual zip operations
        stored_zip = {}
        
        def mock_head_object(Bucket, Key):
            if Key not in stored_zip:
                error_response = {'Error': {'Code': '404'}}
                raise ClientError(error_response, 'head_object')
        
        def mock_get_object(Bucket, Key):
            return {'Body': io.BytesIO(stored_zip[Key])}
        
        def mock_put_object(Bucket, Key, Body, ContentType, **kwargs):
            if isinstance(Body, io.BytesIO):
                Body.seek(0)
                stored_zip[Key] = Body.read()
            else:
                stored_zip[Key] = Body
        
        adapter.s3_client.head_object = Mock(side_effect=mock_head_object)
        adapter.s3_client.get_object = Mock(side_effect=mock_get_object)
        adapter.s3_client.put_object = Mock(side_effect=mock_put_object)
        
        # Upload first file
        url1 = adapter.zipUploadStreaming(
            pack_id="pack123",
            file_path="control-AC-01/ac1.csv",
            file_content=b"access control data"
        )
        assert "evidence-pack-pack123.zip" in url1
        
        # Upload second file
        url2 = adapter.zipUploadStreaming(
            pack_id="pack123",
            file_path="control-REC-02/rec2.csv",
            file_content=b"recovery data"
        )
        assert url1 == url2  # Same zip file
        
        # Download first file
        content1 = adapter.zipDownloadStreaming(
            pack_id="pack123",
            file_path="control-AC-01/ac1.csv"
        )
        assert content1 == b"access control data"
        
        # Download second file
        content2 = adapter.zipDownloadStreaming(
            pack_id="pack123",
            file_path="control-REC-02/rec2.csv"
        )
        assert content2 == b"recovery data"
    
    def test_multiple_control_sets_in_same_pack(self, adapter):
        """Test adding files from different controls to same pack."""
        stored_zip = {}
        
        def mock_head_object(Bucket, Key):
            if Key not in stored_zip:
                error_response = {'Error': {'Code': '404'}}
                raise ClientError(error_response, 'head_object')
        
        def mock_get_object(Bucket, Key):
            return {'Body': io.BytesIO(stored_zip[Key])}
        
        def mock_put_object(Bucket, Key, Body, ContentType, **kwargs):
            if isinstance(Body, io.BytesIO):
                Body.seek(0)
                stored_zip[Key] = Body.read()
            else:
                stored_zip[Key] = Body
        
        adapter.s3_client.head_object = Mock(side_effect=mock_head_object)
        adapter.s3_client.get_object = Mock(side_effect=mock_get_object)
        adapter.s3_client.put_object = Mock(side_effect=mock_put_object)
        
        # Upload from AC-01 control
        adapter.zipUploadStreaming(
            pack_id="pack456",
            file_path="control-AC-01/soc_file.csv",
            file_content=b"SOC data"
        )
        
        # Upload from DSS-01 control
        adapter.zipUploadStreaming(
            pack_id="pack456",
            file_path="control-DSS-01/pci_file.csv",
            file_content=b"PCI data"
        )
        
        # Verify both files exist in the zip
        zip_key = "evidence-pack-pack456.zip"
        zip_buffer = io.BytesIO(stored_zip[zip_key])
        with zipfile.ZipFile(zip_buffer, 'r') as zf:
            files = zf.namelist()
            assert "control-AC-01/soc_file.csv" in files
            assert "control-DSS-01/pci_file.csv" in files
    
    def test_multiple_file_types_in_same_pack(self, adapter):
        """Test adding different file types (CSV, JSON, PDF) to same pack."""
        stored_zip = {}
        
        def mock_head_object(Bucket, Key):
            if Key not in stored_zip:
                error_response = {'Error': {'Code': '404'}}
                raise ClientError(error_response, 'head_object')
        
        def mock_get_object(Bucket, Key):
            return {'Body': io.BytesIO(stored_zip[Key])}
        
        def mock_put_object(Bucket, Key, Body, ContentType, **kwargs):
            if isinstance(Body, io.BytesIO):
                Body.seek(0)
                stored_zip[Key] = Body.read()
            else:
                stored_zip[Key] = Body
        
        adapter.s3_client.head_object = Mock(side_effect=mock_head_object)
        adapter.s3_client.get_object = Mock(side_effect=mock_get_object)
        adapter.s3_client.put_object = Mock(side_effect=mock_put_object)
        
        # Upload CSV audit log export
        adapter.zipUploadStreaming(
            pack_id="pack789",
            file_path="control-AC-01/audit_events.csv",
            file_content=b"timestamp,user,action\n2024-03-18,user1,login"
        )
        
        # Upload JSON for GRC integration
        json_content = b'{"type": "audit_event", "pattern": "policy.decision.made", "description": "Policy decision audit events"}'
        adapter.zipUploadStreaming(
            pack_id="pack789",
            file_path="control-AC-01/evidence_config.json",
            file_content=json_content
        )
        
        # Upload PDF compliance report (mock PDF header)
        pdf_content = b"%PDF-1.4\n%Mock PDF content for compliance report"
        adapter.zipUploadStreaming(
            pack_id="pack789",
            file_path="control-REC-02/compliance_report.pdf",
            file_content=pdf_content
        )
        
        # Verify all file types exist in the zip
        zip_key = "evidence-pack-pack789.zip"
        zip_buffer = io.BytesIO(stored_zip[zip_key])
        with zipfile.ZipFile(zip_buffer, 'r') as zf:
            files = zf.namelist()
            assert "control-AC-01/audit_events.csv" in files
            assert "control-AC-01/evidence_config.json" in files
            assert "control-REC-02/compliance_report.pdf" in files
            
            # Verify content integrity
            assert zf.read("control-AC-01/evidence_config.json") == json_content
            assert zf.read("control-REC-02/compliance_report.pdf") == pdf_content
    
    def test_upload_and_download_json_file(self, adapter):
        """Test complete workflow with JSON evidence files."""
        stored_zip = {}
        
        def mock_head_object(Bucket, Key):
            if Key not in stored_zip:
                error_response = {'Error': {'Code': '404'}}
                raise ClientError(error_response, 'head_object')
        
        def mock_get_object(Bucket, Key):
            return {'Body': io.BytesIO(stored_zip[Key])}
        
        def mock_put_object(Bucket, Key, Body, ContentType, **kwargs):
            if isinstance(Body, io.BytesIO):
                Body.seek(0)
                stored_zip[Key] = Body.read()
            else:
                stored_zip[Key] = Body
        
        adapter.s3_client.head_object = Mock(side_effect=mock_head_object)
        adapter.s3_client.get_object = Mock(side_effect=mock_get_object)
        adapter.s3_client.put_object = Mock(side_effect=mock_put_object)
        
        # JSON evidence 1
        json1 = b'{"type": "audit_event", "pattern": "policy.decision.made", "description": "Policy decision audit events"}'
        adapter.zipUploadStreaming(
            pack_id="json-pack",
            file_path="control-AC-01/evidence1.json",
            file_content=json1
        )
        
        # JSON evidence 2 with filter
        json2 = b'{"type": "audit_event", "pattern": "policy.decision.denied", "filter": {"reason_code": "CROSS_REGION"}, "description": "Cross-region denial events"}'
        adapter.zipUploadStreaming(
            pack_id="json-pack",
            file_path="control-AC-01/evidence2.json",
            file_content=json2
        )
        
        # Download and verify JSON files
        downloaded1 = adapter.zipDownloadStreaming(
            pack_id="json-pack",
            file_path="control-AC-01/evidence1.json"
        )
        assert downloaded1 == json1
        
        downloaded2 = adapter.zipDownloadStreaming(
            pack_id="json-pack",
            file_path="control-AC-01/evidence2.json"
        )
        assert downloaded2 == json2
        
        # Verify JSON can be parsed
        import json
        data1 = json.loads(downloaded1.decode('utf-8'))
        assert data1['pattern'] == "policy.decision.made"
        
        data2 = json.loads(downloaded2.decode('utf-8'))
        assert data2['filter']['reason_code'] == "CROSS_REGION"
