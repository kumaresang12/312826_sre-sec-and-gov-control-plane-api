"""
Unit tests for S3StorageAdapter implementation.

Comprehensive test suite covering initialization, upload, download, error handling,
and edge cases to achieve 80%+ code coverage.
"""
import io
import zipfile
import pytest
from unittest.mock import Mock, patch, MagicMock
from botocore.exceptions import ClientError, NoCredentialsError
from data.storage.s3 import S3StorageAdapter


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
    
    def test_get_folder_path(self, adapter):
        """Test folder path generation."""
        path = adapter._get_folder_path("SOC", "AC-01")
        assert path == "control-set-SOC_control-id-AC-01/"
    
    def test_get_file_path_in_zip(self, adapter):
        """Test file path generation within zip."""
        path = adapter._get_file_path_in_zip("SOC", "AC-01", "test.csv")
        assert path == "control-set-SOC_control-id-AC-01/test.csv"
    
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
        
        result = adapter._create_new_zip("SOC", "AC-01", "test.csv", file_content)
        
        assert isinstance(result, io.BytesIO)
        
        # Verify zip contents
        result.seek(0)
        with zipfile.ZipFile(result, 'r') as zf:
            files = zf.namelist()
            assert len(files) == 1
            assert "control-set-SOC_control-id-AC-01/test.csv" in files
            assert zf.read(files[0]) == file_content
    
    def test_add_file_to_zip(self, adapter):
        """Test adding a file to an existing zip."""
        # Create an existing zip with one file
        existing_zip = io.BytesIO()
        with zipfile.ZipFile(existing_zip, 'w') as zf:
            zf.writestr("control-set-SOC_control-id-AC-01/file1.csv", b"data1")
        
        # Add a new file
        new_file_content = b"data2"
        result = adapter._add_file_to_zip(
            existing_zip,
            "SOC",
            "REC-02",
            "file2.csv",
            new_file_content
        )
        
        assert isinstance(result, io.BytesIO)
        
        # Verify zip contents
        result.seek(0)
        with zipfile.ZipFile(result, 'r') as zf:
            files = zf.namelist()
            assert len(files) == 2
            assert "control-set-SOC_control-id-AC-01/file1.csv" in files
            assert "control-set-SOC_control-id-REC-02/file2.csv" in files
            assert zf.read("control-set-SOC_control-id-AC-01/file1.csv") == b"data1"
            assert zf.read("control-set-SOC_control-id-REC-02/file2.csv") == new_file_content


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
            control_set_name="SOC",
            control_id="AC-01",
            file_name="test.csv",
            file_content=b"test data"
        )
        
        assert result == "s3://test-bucket/evidence-pack-pack123.zip"
        adapter._zip_exists.assert_called_once()
        adapter._create_new_zip.assert_called_once_with(
            "SOC", "AC-01", "test.csv", b"test data"
        )
        adapter._upload_zip.assert_called_once()
    
    def test_upload_subsequent_file_appends_to_zip(self, adapter):
        """Test uploading subsequent files appends to existing zip."""
        existing_zip = io.BytesIO(b"existing zip")
        adapter._zip_exists = Mock(return_value=True)
        adapter._download_zip = Mock(return_value=existing_zip)
        adapter._add_file_to_zip = Mock(return_value=io.BytesIO(b"updated zip"))
        adapter._upload_zip = Mock()
        
        result = adapter.zipUploadStreaming(
            pack_id="pack123",
            control_set_name="SOC",
            control_id="REC-02",
            file_name="test2.csv",
            file_content=b"test data 2"
        )
        
        assert result == "s3://test-bucket/evidence-pack-pack123.zip"
        adapter._zip_exists.assert_called_once()
        adapter._download_zip.assert_called_once()
        adapter._add_file_to_zip.assert_called_once_with(
            existing_zip, "SOC", "REC-02", "test2.csv", b"test data 2"
        )
        adapter._upload_zip.assert_called_once()
    
    def test_upload_validates_pack_id(self, adapter):
        """Test that upload validates pack_id parameter."""
        with pytest.raises(ValueError, match="pack_id is required"):
            adapter.zipUploadStreaming(
                pack_id="",
                control_set_name="SOC",
                control_id="AC-01",
                file_name="test.csv",
                file_content=b"test"
            )
    
    def test_upload_validates_control_set_name(self, adapter):
        """Test that upload validates control_set_name parameter."""
        with pytest.raises(ValueError, match="control_set_name is required"):
            adapter.zipUploadStreaming(
                pack_id="pack123",
                control_set_name="",
                control_id="AC-01",
                file_name="test.csv",
                file_content=b"test"
            )
    
    def test_upload_validates_control_id(self, adapter):
        """Test that upload validates control_id parameter."""
        with pytest.raises(ValueError, match="control_id is required"):
            adapter.zipUploadStreaming(
                pack_id="pack123",
                control_set_name="SOC",
                control_id="",
                file_name="test.csv",
                file_content=b"test"
            )
    
    def test_upload_validates_file_name(self, adapter):
        """Test that upload validates file_name parameter."""
        with pytest.raises(ValueError, match="file_name is required"):
            adapter.zipUploadStreaming(
                pack_id="pack123",
                control_set_name="SOC",
                control_id="AC-01",
                file_name="",
                file_content=b"test"
            )
    
    def test_upload_validates_file_content_type(self, adapter):
        """Test that upload validates file_content is bytes."""
        with pytest.raises(ValueError, match="file_content must be bytes"):
            adapter.zipUploadStreaming(
                pack_id="pack123",
                control_set_name="SOC",
                control_id="AC-01",
                file_name="test.csv",
                file_content="not bytes"
            )
    
    def test_upload_handles_s3_errors(self, adapter):
        """Test that upload handles S3 errors gracefully."""
        adapter._zip_exists = Mock(side_effect=Exception("S3 error"))
        
        with pytest.raises(Exception, match="S3 error"):
            adapter.zipUploadStreaming(
                pack_id="pack123",
                control_set_name="SOC",
                control_id="AC-01",
                file_name="test.csv",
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
            zf.writestr("control-set-SOC_control-id-AC-01/test.csv", b"file content")
        
        adapter._zip_exists = Mock(return_value=True)
        adapter._download_zip = Mock(return_value=zip_buffer)
        
        result = adapter.zipDownloadStreaming(
            pack_id="pack123",
            control_set_name="SOC",
            control_id="AC-01",
            file_name="test.csv"
        )
        
        assert result == b"file content"
        adapter._zip_exists.assert_called_once()
        adapter._download_zip.assert_called_once()
    
    def test_download_validates_pack_id(self, adapter):
        """Test that download validates pack_id parameter."""
        with pytest.raises(ValueError, match="pack_id is required"):
            adapter.zipDownloadStreaming(
                pack_id="",
                control_set_name="SOC",
                control_id="AC-01",
                file_name="test.csv"
            )
    
    def test_download_validates_control_set_name(self, adapter):
        """Test that download validates control_set_name parameter."""
        with pytest.raises(ValueError, match="control_set_name is required"):
            adapter.zipDownloadStreaming(
                pack_id="pack123",
                control_set_name="",
                control_id="AC-01",
                file_name="test.csv"
            )
    
    def test_download_validates_control_id(self, adapter):
        """Test that download validates control_id parameter."""
        with pytest.raises(ValueError, match="control_id is required"):
            adapter.zipDownloadStreaming(
                pack_id="pack123",
                control_set_name="SOC",
                control_id="",
                file_name="test.csv"
            )
    
    def test_download_validates_file_name(self, adapter):
        """Test that download validates file_name parameter."""
        with pytest.raises(ValueError, match="file_name is required"):
            adapter.zipDownloadStreaming(
                pack_id="pack123",
                control_set_name="SOC",
                control_id="AC-01",
                file_name=""
            )
    
    def test_download_raises_error_when_zip_not_found(self, adapter):
        """Test that download raises FileNotFoundError when zip doesn't exist."""
        adapter._zip_exists = Mock(return_value=False)
        
        with pytest.raises(FileNotFoundError, match="Zip file not found"):
            adapter.zipDownloadStreaming(
                pack_id="pack123",
                control_set_name="SOC",
                control_id="AC-01",
                file_name="test.csv"
            )
    
    def test_download_raises_error_when_file_not_in_zip(self, adapter):
        """Test that download raises FileNotFoundError when file not in zip."""
        # Create a zip without the requested file
        zip_buffer = io.BytesIO()
        with zipfile.ZipFile(zip_buffer, 'w') as zf:
            zf.writestr("control-set-SOC_control-id-OTHER/other.csv", b"other content")
        
        adapter._zip_exists = Mock(return_value=True)
        adapter._download_zip = Mock(return_value=zip_buffer)
        
        with pytest.raises(FileNotFoundError, match="File not found in zip"):
            adapter.zipDownloadStreaming(
                pack_id="pack123",
                control_set_name="SOC",
                control_id="AC-01",
                file_name="test.csv"
            )
    
    def test_download_handles_s3_errors(self, adapter):
        """Test that download handles S3 errors gracefully."""
        adapter._zip_exists = Mock(return_value=True)
        adapter._download_zip = Mock(side_effect=Exception("S3 error"))
        
        with pytest.raises(Exception, match="S3 error"):
            adapter.zipDownloadStreaming(
                pack_id="pack123",
                control_set_name="SOC",
                control_id="AC-01",
                file_name="test.csv"
            )


class TestS3StorageAdapterGetS3Url:
    """Test suite for get_s3_url helper method."""
    
    @pytest.fixture
    def adapter(self):
        """Create an S3StorageAdapter instance for testing."""
        config = {"bucketName": "test-bucket"}
        with patch('boto3.client'):
            return S3StorageAdapter(config)
    
    def test_get_s3_url_standard(self, adapter):
        """Test getting standard S3 URL."""
        url = adapter.get_s3_url("pack123")
        assert url == "s3://test-bucket/evidence-pack-pack123.zip"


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
        
        def mock_put_object(Bucket, Key, Body, ContentType):
            stored_zip[Key] = Body
        
        adapter.s3_client.head_object = Mock(side_effect=mock_head_object)
        adapter.s3_client.get_object = Mock(side_effect=mock_get_object)
        adapter.s3_client.put_object = Mock(side_effect=mock_put_object)
        
        # Upload first file
        url1 = adapter.zipUploadStreaming(
            pack_id="pack123",
            control_set_name="SOC",
            control_id="AC-01",
            file_name="ac1.csv",
            file_content=b"access control data"
        )
        assert "evidence-pack-pack123.zip" in url1
        
        # Upload second file
        url2 = adapter.zipUploadStreaming(
            pack_id="pack123",
            control_set_name="SOC",
            control_id="REC-02",
            file_name="rec2.csv",
            file_content=b"recovery data"
        )
        assert url1 == url2  # Same zip file
        
        # Download first file
        content1 = adapter.zipDownloadStreaming(
            pack_id="pack123",
            control_set_name="SOC",
            control_id="AC-01",
            file_name="ac1.csv"
        )
        assert content1 == b"access control data"
        
        # Download second file
        content2 = adapter.zipDownloadStreaming(
            pack_id="pack123",
            control_set_name="SOC",
            control_id="REC-02",
            file_name="rec2.csv"
        )
        assert content2 == b"recovery data"
    
    def test_multiple_control_sets_in_same_pack(self, adapter):
        """Test adding files from different control sets to same pack."""
        stored_zip = {}
        
        def mock_head_object(Bucket, Key):
            if Key not in stored_zip:
                error_response = {'Error': {'Code': '404'}}
                raise ClientError(error_response, 'head_object')
        
        def mock_get_object(Bucket, Key):
            return {'Body': io.BytesIO(stored_zip[Key])}
        
        def mock_put_object(Bucket, Key, Body, ContentType):
            stored_zip[Key] = Body
        
        adapter.s3_client.head_object = Mock(side_effect=mock_head_object)
        adapter.s3_client.get_object = Mock(side_effect=mock_get_object)
        adapter.s3_client.put_object = Mock(side_effect=mock_put_object)
        
        # Upload from SOC control set
        adapter.zipUploadStreaming(
            pack_id="pack456",
            control_set_name="SOC",
            control_id="AC-01",
            file_name="soc_file.csv",
            file_content=b"SOC data"
        )
        
        # Upload from PCI control set
        adapter.zipUploadStreaming(
            pack_id="pack456",
            control_set_name="PCI",
            control_id="DSS-01",
            file_name="pci_file.csv",
            file_content=b"PCI data"
        )
        
        # Verify both files exist in the zip
        zip_key = "evidence-pack-pack456.zip"
        zip_buffer = io.BytesIO(stored_zip[zip_key])
        with zipfile.ZipFile(zip_buffer, 'r') as zf:
            files = zf.namelist()
            assert "control-set-SOC_control-id-AC-01/soc_file.csv" in files
            assert "control-set-PCI_control-id-DSS-01/pci_file.csv" in files
    
    def test_multiple_file_types_in_same_pack(self, adapter):
        """Test adding different file types (CSV, JSON, PDF) to same pack."""
        stored_zip = {}
        
        def mock_head_object(Bucket, Key):
            if Key not in stored_zip:
                error_response = {'Error': {'Code': '404'}}
                raise ClientError(error_response, 'head_object')
        
        def mock_get_object(Bucket, Key):
            return {'Body': io.BytesIO(stored_zip[Key])}
        
        def mock_put_object(Bucket, Key, Body, ContentType):
            stored_zip[Key] = Body
        
        adapter.s3_client.head_object = Mock(side_effect=mock_head_object)
        adapter.s3_client.get_object = Mock(side_effect=mock_get_object)
        adapter.s3_client.put_object = Mock(side_effect=mock_put_object)
        
        # Upload CSV audit log export
        adapter.zipUploadStreaming(
            pack_id="pack789",
            control_set_name="SOC",
            control_id="AC-01",
            file_name="audit_events.csv",
            file_content=b"timestamp,user,action\n2024-03-18,user1,login"
        )
        
        # Upload JSON for GRC integration
        json_content = b'{"type": "audit_event", "pattern": "policy.decision.made", "description": "Policy decision audit events"}'
        adapter.zipUploadStreaming(
            pack_id="pack789",
            control_set_name="SOC",
            control_id="AC-01",
            file_name="evidence_config.json",
            file_content=json_content
        )
        
        # Upload PDF compliance report (mock PDF header)
        pdf_content = b"%PDF-1.4\n%Mock PDF content for compliance report"
        adapter.zipUploadStreaming(
            pack_id="pack789",
            control_set_name="SOC",
            control_id="REC-02",
            file_name="compliance_report.pdf",
            file_content=pdf_content
        )
        
        # Verify all file types exist in the zip
        zip_key = "evidence-pack-pack789.zip"
        zip_buffer = io.BytesIO(stored_zip[zip_key])
        with zipfile.ZipFile(zip_buffer, 'r') as zf:
            files = zf.namelist()
            assert "control-set-SOC_control-id-AC-01/audit_events.csv" in files
            assert "control-set-SOC_control-id-AC-01/evidence_config.json" in files
            assert "control-set-SOC_control-id-REC-02/compliance_report.pdf" in files
            
            # Verify content integrity
            assert zf.read("control-set-SOC_control-id-AC-01/evidence_config.json") == json_content
            assert zf.read("control-set-SOC_control-id-REC-02/compliance_report.pdf") == pdf_content
    
    def test_upload_and_download_json_file(self, adapter):
        """Test complete workflow with JSON evidence files."""
        stored_zip = {}
        
        def mock_head_object(Bucket, Key):
            if Key not in stored_zip:
                error_response = {'Error': {'Code': '404'}}
                raise ClientError(error_response, 'head_object')
        
        def mock_get_object(Bucket, Key):
            return {'Body': io.BytesIO(stored_zip[Key])}
        
        def mock_put_object(Bucket, Key, Body, ContentType):
            stored_zip[Key] = Body
        
        adapter.s3_client.head_object = Mock(side_effect=mock_head_object)
        adapter.s3_client.get_object = Mock(side_effect=mock_get_object)
        adapter.s3_client.put_object = Mock(side_effect=mock_put_object)
        
        # JSON evidence 1
        json1 = b'{"type": "audit_event", "pattern": "policy.decision.made", "description": "Policy decision audit events"}'
        adapter.zipUploadStreaming(
            pack_id="json-pack",
            control_set_name="SOC",
            control_id="AC-01",
            file_name="evidence1.json",
            file_content=json1
        )
        
        # JSON evidence 2 with filter
        json2 = b'{"type": "audit_event", "pattern": "policy.decision.denied", "filter": {"reason_code": "CROSS_REGION"}, "description": "Cross-region denial events"}'
        adapter.zipUploadStreaming(
            pack_id="json-pack",
            control_set_name="SOC",
            control_id="AC-01",
            file_name="evidence2.json",
            file_content=json2
        )
        
        # Download and verify JSON files
        downloaded1 = adapter.zipDownloadStreaming(
            pack_id="json-pack",
            control_set_name="SOC",
            control_id="AC-01",
            file_name="evidence1.json"
        )
        assert downloaded1 == json1
        
        downloaded2 = adapter.zipDownloadStreaming(
            pack_id="json-pack",
            control_set_name="SOC",
            control_id="AC-01",
            file_name="evidence2.json"
        )
        assert downloaded2 == json2
        
        # Verify JSON can be parsed
        import json
        data1 = json.loads(downloaded1.decode('utf-8'))
        assert data1['pattern'] == "policy.decision.made"
        
        data2 = json.loads(downloaded2.decode('utf-8'))
        assert data2['filter']['reason_code'] == "CROSS_REGION"
