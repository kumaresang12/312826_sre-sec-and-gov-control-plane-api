"""
Unit tests for StorageAdapter interface.

Tests verify that the abstract base class enforces the correct interface
and that implementations properly raise NotImplementedError for unsupported methods.
"""
import pytest
from data.storageAdapter import StorageAdapter


class ConcreteStorageAdapter(StorageAdapter):
    """
    Concrete implementation of StorageAdapter for testing.
    All methods raise NotImplementedError as expected for abstract methods.
    """
    
    @property
    def streaming(self) -> bool:
        return True
    
    def zipUpload(self, *args, **kwargs) -> str:
        raise NotImplementedError("zipUpload is not implemented")
    
    def zipUploadStreaming(
        self,
        pack_id: str,
        control_set_name: str,
        control_id: str,
        file_name: str,
        file_content: bytes
    ) -> str:
        raise NotImplementedError("zipUploadStreaming is not implemented")
    
    def zipDownload(self, *args, **kwargs) -> bytes:
        raise NotImplementedError("zipDownload is not implemented")
    
    def zipDownloadStreaming(
        self,
        pack_id: str,
        control_set_name: str,
        control_id: str,
        file_name: str
    ) -> bytes:
        raise NotImplementedError("zipDownloadStreaming is not implemented")


class TestStorageAdapter:
    """Test suite for StorageAdapter abstract base class."""
    
    def test_cannot_instantiate_abstract_class(self):
        """Test that StorageAdapter cannot be instantiated directly."""
        with pytest.raises(TypeError):
            StorageAdapter()
    
    def test_concrete_implementation_has_streaming_property(self):
        """Test that concrete implementation must have streaming property."""
        adapter = ConcreteStorageAdapter()
        assert hasattr(adapter, 'streaming')
        assert isinstance(adapter.streaming, bool)
        assert adapter.streaming is True
    
    def test_concrete_implementation_has_zipUpload_method(self):
        """Test that concrete implementation has zipUpload method."""
        adapter = ConcreteStorageAdapter()
        assert hasattr(adapter, 'zipUpload')
        assert callable(adapter.zipUpload)
    
    def test_concrete_implementation_has_zipUploadStreaming_method(self):
        """Test that concrete implementation has zipUploadStreaming method."""
        adapter = ConcreteStorageAdapter()
        assert hasattr(adapter, 'zipUploadStreaming')
        assert callable(adapter.zipUploadStreaming)
    
    def test_concrete_implementation_has_zipDownload_method(self):
        """Test that concrete implementation has zipDownload method."""
        adapter = ConcreteStorageAdapter()
        assert hasattr(adapter, 'zipDownload')
        assert callable(adapter.zipDownload)
    
    def test_concrete_implementation_has_zipDownloadStreaming_method(self):
        """Test that concrete implementation has zipDownloadStreaming method."""
        adapter = ConcreteStorageAdapter()
        assert hasattr(adapter, 'zipDownloadStreaming')
        assert callable(adapter.zipDownloadStreaming)
    
    def test_zipUpload_raises_not_implemented(self):
        """Test that zipUpload raises NotImplementedError."""
        adapter = ConcreteStorageAdapter()
        with pytest.raises(NotImplementedError):
            adapter.zipUpload()
    
    def test_zipUploadStreaming_raises_not_implemented(self):
        """Test that zipUploadStreaming raises NotImplementedError in base implementation."""
        adapter = ConcreteStorageAdapter()
        with pytest.raises(NotImplementedError):
            adapter.zipUploadStreaming(
                pack_id="test",
                control_set_name="SOC",
                control_id="AC-01",
                file_name="test.csv",
                file_content=b"test"
            )
    
    def test_zipDownload_raises_not_implemented(self):
        """Test that zipDownload raises NotImplementedError."""
        adapter = ConcreteStorageAdapter()
        with pytest.raises(NotImplementedError):
            adapter.zipDownload()
    
    def test_zipDownloadStreaming_raises_not_implemented(self):
        """Test that zipDownloadStreaming raises NotImplementedError in base implementation."""
        adapter = ConcreteStorageAdapter()
        with pytest.raises(NotImplementedError):
            adapter.zipDownloadStreaming(
                pack_id="test",
                control_set_name="SOC",
                control_id="AC-01",
                file_name="test.csv"
            )
    
    def test_interface_method_signatures(self):
        """Test that interface methods have correct signatures."""
        adapter = ConcreteStorageAdapter()
        
        # Check zipUploadStreaming signature
        import inspect
        sig = inspect.signature(adapter.zipUploadStreaming)
        assert 'pack_id' in sig.parameters
        assert 'control_set_name' in sig.parameters
        assert 'control_id' in sig.parameters
        assert 'file_name' in sig.parameters
        assert 'file_content' in sig.parameters
        
        # Check zipDownloadStreaming signature
        sig = inspect.signature(adapter.zipDownloadStreaming)
        assert 'pack_id' in sig.parameters
        assert 'control_set_name' in sig.parameters
        assert 'control_id' in sig.parameters
        assert 'file_name' in sig.parameters


class TestStorageAdapterBaseClassMethods:
    """Test suite for StorageAdapter base class method implementations."""
    
    class AdapterCallingSuper(StorageAdapter):
        """Concrete adapter that calls super() methods to test base class implementation."""
        
        @property
        def streaming(self) -> bool:
            return True
        
        def zipUpload(self, *args, **kwargs) -> str:
            # Call parent implementation to cover base class NotImplementedError
            return super().zipUpload(*args, **kwargs)
        
        def zipUploadStreaming(
            self,
            pack_id: str,
            control_set_name: str,
            control_id: str,
            file_name: str,
            file_content: bytes
        ) -> str:
            raise NotImplementedError("Not needed for this test")
        
        def zipDownload(self, *args, **kwargs) -> bytes:
            # Call parent implementation to cover base class NotImplementedError
            return super().zipDownload(*args, **kwargs)
        
        def zipDownloadStreaming(
            self,
            pack_id: str,
            control_set_name: str,
            control_id: str,
            file_name: str
        ) -> bytes:
            raise NotImplementedError("Not needed for this test")
    
    def test_base_class_zipUpload_raises_not_implemented(self):
        """Test that base class zipUpload raises NotImplementedError."""
        adapter = self.AdapterCallingSuper()
        with pytest.raises(NotImplementedError, match="zipUpload is not implemented for streaming adapters"):
            adapter.zipUpload()
    
    def test_base_class_zipDownload_raises_not_implemented(self):
        """Test that base class zipDownload raises NotImplementedError."""
        adapter = self.AdapterCallingSuper()
        with pytest.raises(NotImplementedError, match="zipDownload is not implemented for streaming adapters"):
            adapter.zipDownload()
