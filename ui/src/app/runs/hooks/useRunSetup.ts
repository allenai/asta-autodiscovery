import { useState, useEffect, useRef, useCallback, useMemo } from 'react';
import debounce from 'lodash.debounce';

import { useViewerCredits } from '@/contexts/ViewerCreditsContext';
import { useViewerRuns } from '@/contexts/ViewerRunsContext';
import { useToasts } from '@/contexts/ToastsContext';
import { getRunsApi } from '@/api/RunsApi';
import { getUserApi, type DatalibDirFromApi, type DatalibScope } from '@/api/UserApi';
import { getRunFromApi, getRunDetailsFromApi } from '@/types/Run';
import { uploadDatasetFile, type UploadTarget } from '@/api/datasetUpload';
import { PRELOADED_DATASETS } from '@/runs/utils/preloadedDatasets';
import {
    creditsForExperiments,
    freeExperimentsPerRun,
    maxExperimentsForCredits,
} from '@/utils/credits';

// Matches DEFAULT_EXPERIMENT_LIMIT in api/utils/credits.py; the budget cap when credits are disabled
const MAX_EXPERIMENTS_PER_RUN = 500;

export const MCTS_SELECTION = {
    PROGRESSIVE_WIDENING: {
        value: 'pw',
        label: 'MCTS with Progressive Widening',
    },
    UCB1_RECURSIVE: { value: 'ucb1_recursive', label: 'UCB1 Recursive' },
};

export type Dataset = {
    filename: string;
    description: string;
    path?: string;
};

type Settings = {
    // metadata
    name: string;
    datasetsDescription: string;
    domain: string;
    datasets: Dataset[];
    intent: string;

    // advanced settings
    nExperiments: number;
    explorationWeight: number;
    mctsSelection: string;
    surprisalWidth: number;
    evidenceWeight: number;
    nWarmstart: number;

    // Lineage (read-only, preserved across saves)
    parentRunId: string | null;
    parentRunName: string | null;
};

interface UseRunSetupProps {
    runid: string;
    onSubmitSuccess: () => void;
    debounceSaveMs?: number;
}

export interface SelectedFile {
    file: File;
    description: string;
}

export enum UploadStatus {
    PENDING = 'pending',
    UPLOADING = 'uploading',
    COMPLETED = 'completed',
    ERROR = 'error',
}

export interface FileUploadState {
    file: File;
    description: string;
    status: UploadStatus;
    progress: number; // 0-100
    uploadedBytes: number;
    totalBytes: number;
    secondsRemaining: number | null; // seconds, null while calculating
    uploadStartTime: number | null;
    uploadUrl: string | null;
    storagePath: string | null;
    error: string | null;
    abortController: AbortController | null;
}

interface FieldErrors {
    name?: string;
    datasets?: string;
    datasetsDescription?: string;
    nExperiments?: string;
}

export function useRunSetup({ runid, onSubmitSuccess, debounceSaveMs = 3000 }: UseRunSetupProps) {
    const { credits, creditsEnabled } = useViewerCredits();
    const { updateViewerRun, viewerRuns } = useViewerRuns();
    const { addErrorToast } = useToasts();
    const api = getRunsApi();
    const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
    const [hasAi1Permission, setHasAi1Permission] = useState(false);
    const [preloadedDescs, setPreloadedDescs] = useState<Record<string, string>>({});
    // Data library: read-only directories already in storage, mounted into the run
    // as-is (no upload). `availableDatalibDirs` is what the user can pick from, both
    // global (shared with all users) and the user's own; `scope` is always set. A
    // global and a user directory may share a name, so selections are tracked per
    // scope. The selected sets may also hold names restored from a draft or fork
    // that no longer exist, so the user can see and deselect them.
    const [availableDatalibDirs, setAvailableDatalibDirs] = useState<
        (DatalibDirFromApi & { scope: DatalibScope })[]
    >([]);
    const [selectedDatalibDirs, setSelectedDatalibDirs] = useState<Set<string>>(new Set());
    const [selectedGlobalDatalibDirs, setSelectedGlobalDatalibDirs] = useState<Set<string>>(
        new Set()
    );
    const selectedPreloadedDatasets = useMemo(() => {
        if (!hasAi1Permission) return [];
        return PRELOADED_DATASETS.filter((d) => selectedIds.has(d.id)).map((d) => ({
            ...d,
            description: preloadedDescs[d.id] ?? d.description,
        }));
    }, [selectedIds, preloadedDescs, hasAi1Permission]);

    const creditsAvailable = credits?.available ?? 0;
    const experimentsPerCredit = credits?.experiments_per_credit ?? 1;
    // Set when the credits backend could not identify the viewer; no runs until it can.
    const creditsAccountError = (creditsEnabled && credits?.account_error) || null;
    const outOfCredits = creditsEnabled && !creditsAccountError && creditsAvailable <= 0;
    const maxExperiments = creditsEnabled
        ? Math.min(
              maxExperimentsForCredits(creditsAvailable, experimentsPerCredit),
              MAX_EXPERIMENTS_PER_RUN
          )
        : MAX_EXPERIMENTS_PER_RUN;
    const budgetError = creditsAccountError
        ? 'Your credits could not be loaded'
        : outOfCredits
          ? 'You have no credits left'
          : `Must be between 1 and ${maxExperiments}`;

    // Get max file size from the run
    const maxFileSize = viewerRuns?.[runid]?.maxFileSize || null;

    // Dataset upload state
    const [fileUploads, setFileUploads] = useState<FileUploadState[]>([]);
    const [settings, setSettings] = useState<Settings>({
        name: '',
        datasetsDescription: '',
        domain: '',
        datasets: [],
        nExperiments: 4,
        intent: '',
        explorationWeight: 2,
        mctsSelection: MCTS_SELECTION.PROGRESSIVE_WIDENING.value,
        surprisalWidth: 0.2,
        evidenceWeight: 2,
        nWarmstart: 0,
        parentRunId: null,
        parentRunName: null,
    });

    // Field validation errors
    const [fieldErrors, setFieldErrors] = useState<FieldErrors>({});

    // Submission state
    const [isSubmitting, setIsSubmitting] = useState(false);
    const [formError, setFormError] = useState<string | null>(null);

    // Loading state for initial run fetch
    const [isLoading, setIsLoading] = useState(true);

    // Saving state for debounced saves
    const [isSaving, setIsSaving] = useState(false);
    const savingTimeoutRef = useRef<NodeJS.Timeout | null>(null);

    // Fetch run metadata on mount and prepopulate form
    useEffect(() => {
        const fetchRunMetadata = async () => {
            setIsLoading(true);
            try {
                // No userid needed - API will use authenticated user
                const { data } = await api.getRun({ runId: runid });
                setHasAi1Permission(data.can_view_datasets ?? false);
                const run = getRunFromApi(data);
                const { metadata } = run;

                if (metadata) {
                    setSettings((prev) => ({
                        ...prev,
                        name: metadata.name || '',
                        datasetsDescription: metadata.description || '',
                        domain: metadata.domain || '',
                        intent: metadata.intent || '',
                        nExperiments: metadata.nExperiments ?? prev.nExperiments,
                        explorationWeight: metadata.explorationWeight ?? prev.explorationWeight,
                        mctsSelection: metadata.mctsSelection ?? prev.mctsSelection,
                        surprisalWidth: metadata.surprisalWidth ?? prev.surprisalWidth,
                        evidenceWeight: metadata.evidenceWeight ?? prev.evidenceWeight,
                        nWarmstart: metadata.nWarmstart ?? prev.nWarmstart,
                        parentRunId: metadata.parentRunId ?? null,
                        parentRunName: metadata.parentRunName ?? null,
                    }));

                    setSelectedDatalibDirs(new Set(metadata.datalibDirs));
                    setSelectedGlobalDatalibDirs(new Set(metadata.globalDatalibDirs));

                    // Populate fileUploads from saved datasets
                    if (metadata?.datasets && metadata.datasets.length > 0) {
                        const uploadStates: FileUploadState[] = metadata.datasets.map((dataset) => {
                            // Use saved content_type and file_size_bytes if available
                            const contentType = dataset.contentType || 'application/octet-stream';
                            const fileSize = dataset.fileSizeBytes || 0;

                            // Create placeholder File object from filename
                            // The actual file content is already in GCS, so we just need the metadata
                            const placeholderFile = new File([], dataset.name, {
                                type: contentType,
                            });

                            return {
                                file: placeholderFile,
                                description: dataset.description || '',
                                status: UploadStatus.COMPLETED,
                                progress: 100,
                                uploadedBytes: fileSize,
                                totalBytes: fileSize,
                                secondsRemaining: 0,
                                uploadStartTime: null,
                                uploadUrl: null,
                                storagePath: null, // Could reconstruct from userid/runid/filename if needed
                                error: null,
                                abortController: null,
                            };
                        });

                        setFileUploads(uploadStates);
                    }
                }
            } catch (err) {
                console.error('Error fetching run metadata:', err);
            } finally {
                setIsLoading(false);
            }
        };

        fetchRunMetadata();
    }, [runid, api]);

    // Fetch the viewer's data library directories. Failure (or no directories)
    // simply hides the picker; it never blocks setting up a run.
    useEffect(() => {
        let cancelled = false;
        getUserApi()
            .getViewerDatalib()
            .then(({ data }) => {
                if (cancelled) return;
                // Older responses have no `scope`; those entries are the user's own.
                setAvailableDatalibDirs(
                    (data.dirs ?? []).map((d) => ({ ...d, scope: d.scope ?? 'user' }))
                );
            })
            .catch((err) => {
                console.error('Error fetching data library directories:', err);
            });
        return () => {
            cancelled = true;
        };
    }, []);

    // Warn user before leaving page if uploads are in progress
    useEffect(() => {
        const handleBeforeUnload = (e: BeforeUnloadEvent) => {
            const hasActiveUploads = fileUploads.some((u) => u.status === UploadStatus.UPLOADING);
            if (hasActiveUploads) {
                e.preventDefault();
                e.returnValue = true;
                return e.returnValue;
            }
        };

        window.addEventListener('beforeunload', handleBeforeUnload);
        return () => window.removeEventListener('beforeunload', handleBeforeUnload);
    }, [fileUploads]);

    // Auto-start pending uploads with ref to track started uploads by filename+size
    const startedUploadsRef = useRef<Set<string>>(new Set());

    // Track if metadata save is in progress to prevent concurrent saves
    const isSavingMetadata = useRef<boolean>(false);

    // Keep refs to latest state for saveDatasetMetadata to avoid stale closures
    const fileUploadsRef = useRef(fileUploads);
    const settingsRef = useRef(settings);
    const selectedPreloadedRef = useRef(selectedPreloadedDatasets);
    const selectedDatalibRef = useRef(selectedDatalibDirs);
    const selectedGlobalDatalibRef = useRef(selectedGlobalDatalibDirs);

    useEffect(() => {
        fileUploadsRef.current = fileUploads;
    }, [fileUploads]);

    useEffect(() => {
        settingsRef.current = settings;
    }, [settings]);

    useEffect(() => {
        selectedPreloadedRef.current = selectedPreloadedDatasets;
    }, [selectedPreloadedDatasets]);

    useEffect(() => {
        selectedDatalibRef.current = selectedDatalibDirs;
    }, [selectedDatalibDirs]);

    useEffect(() => {
        selectedGlobalDatalibRef.current = selectedGlobalDatalibDirs;
    }, [selectedGlobalDatalibDirs]);

    useEffect(() => {
        fileUploads.forEach((upload, index) => {
            // Create unique key for this upload
            const uploadKey = `${upload.file.name}-${upload.file.size}-${index}`;

            if (
                upload.status === UploadStatus.PENDING &&
                !startedUploadsRef.current.has(uploadKey)
            ) {
                startedUploadsRef.current.add(uploadKey);
                // Use setTimeout to ensure state is fully committed
                setTimeout(() => {
                    startUpload(index);
                    // Clean up ref after starting
                    startedUploadsRef.current.delete(uploadKey);
                }, 10);
            }
        });
    }, [fileUploads]);

    const updateUploadState = (index: number, updates: Partial<FileUploadState>) => {
        setFileUploads((prev) =>
            prev.map((upload, i) => (i === index ? { ...upload, ...updates } : upload))
        );
    };

    const getCombinedDatasets = () => {
        const uploads = fileUploadsRef.current
            .filter((upload) => upload.status === UploadStatus.COMPLETED)
            .map((upload) => ({
                name: upload.file.name,
                description: upload.description || '',
                content_type: upload.file.type || 'application/octet-stream',
                file_size_bytes: upload.totalBytes || upload.file.size,
                url: null,
            }));

        const preloaded = selectedPreloadedRef.current.map((ds) => ({
            name: ds.filename, // This MUST match the filename the agent expects
            description: ds.description,
            content_type: 'application/octet-stream',
            file_size_bytes: 0,
            preloaded_id: ds.id,
        }));

        return [...uploads, ...preloaded];
    };

    const getSelectedDatalibDirs = () => Array.from(selectedDatalibRef.current).sort();
    const getSelectedGlobalDatalibDirs = () => Array.from(selectedGlobalDatalibRef.current).sort();

    const saveDatasetMetadata = useCallback(async () => {
        // Prevent concurrent saves
        if (isSavingMetadata.current) {
            return;
        }

        const saveStartTime = Date.now();
        setIsSaving(true);

        try {
            isSavingMetadata.current = true;

            const datasets = getCombinedDatasets();
            const currentSettings = settingsRef.current;
            const metadata = {
                // Descriptive metadata
                name: currentSettings.name.trim(),
                description: currentSettings.datasetsDescription.trim(),
                domain: currentSettings.domain.trim(),
                intent: currentSettings.intent.trim(),
                datasets,
                datalib_dirs: getSelectedDatalibDirs(),
                global_datalib_dirs: getSelectedGlobalDatalibDirs(),
                // Job configuration parameters
                n_experiments: currentSettings.nExperiments,
                exploration_weight: currentSettings.explorationWeight,
                mcts_selection: currentSettings.mctsSelection,
                surprisal_width: currentSettings.surprisalWidth,
                evidence_weight: currentSettings.evidenceWeight,
                n_warmstart: currentSettings.nWarmstart,
                // Lineage
                lineage: {
                    parent_run_id: currentSettings.parentRunId ?? null,
                    parent_run_name: currentSettings.parentRunName ?? null,
                },
            };

            await api.saveMetadata(runid, metadata);
        } catch (err) {
            console.error('Failed to save dataset metadata:', err);
            // Show error notification to user
            setFormError(
                `Failed to save file metadata: ${err instanceof Error ? err.message : 'Unknown error'}`
            );
            // Note: Don't throw - this is a background save, shouldn't block workflow
        } finally {
            isSavingMetadata.current = false;

            // Ensure indicator shows for at least 1000ms
            const elapsed = Date.now() - saveStartTime;
            const remainingTime = Math.max(0, 1000 - elapsed);

            if (savingTimeoutRef.current) {
                clearTimeout(savingTimeoutRef.current);
            }

            savingTimeoutRef.current = setTimeout(() => {
                setIsSaving(false);
            }, remainingTime);
        }
    }, [api, runid]);

    const uploadFile = async (
        index: number,
        target: UploadTarget,
        file: File,
        uploadStartTime: number
    ): Promise<void> => {
        const abortController = new AbortController();
        updateUploadState(index, { abortController });

        await uploadDatasetFile({
            file,
            target,
            uploadStartTime,
            onProgress: (progressEvent) => {
                updateUploadState(index, {
                    progress: progressEvent.progress,
                    uploadedBytes: progressEvent.uploadedBytes,
                    secondsRemaining: progressEvent.secondsRemaining,
                });
            },
            onComplete: () => {
                updateUploadState(index, {
                    status: UploadStatus.COMPLETED,
                    progress: 100,
                    secondsRemaining: 0,
                });
                // Save metadata immediately after upload completes
                // Use setTimeout to ensure state update completes first
                setTimeout(() => saveDatasetMetadata(), 100);
            },
            onError: (error) => {
                updateUploadState(index, {
                    status: UploadStatus.ERROR,
                    error: error.message,
                });
            },
            abortSignal: abortController.signal,
        });
    };

    const startUpload = useCallback(
        async (index: number) => {
            const currentUpload: FileUploadState = fileUploads[index];
            if (!currentUpload) {
                // Upload not found - may have been removed or timing issue
                return;
            }

            // Skip if already uploading or completed
            if (currentUpload.status !== UploadStatus.PENDING) {
                return;
            }

            // Store file info before async operations
            const { file } = currentUpload;
            const uploadStartTime = Date.now();

            try {
                updateUploadState(index, {
                    status: UploadStatus.UPLOADING,
                    uploadStartTime,
                    error: null,
                });

                // Request presigned URL from backend
                const { data } = await api.generateUploadUrl({
                    runid,
                    filename: file.name,
                    contentType: file.type || 'application/octet-stream',
                    fileSizeBytes: file.size,
                });

                updateUploadState(index, {
                    uploadUrl: data.upload_url,
                    storagePath: data.storage_path,
                });

                await uploadFile(
                    index,
                    {
                        url: data.upload_url,
                        method: data.upload_method,
                        fields: data.upload_fields,
                    },
                    file,
                    uploadStartTime
                );
            } catch (err) {
                console.error('Upload failed:', err);
                const errorMessage = err instanceof Error ? err.message : 'Upload failed';
                updateUploadState(index, {
                    status: UploadStatus.ERROR,
                    error: errorMessage,
                });
            }
        },
        [fileUploads, runid]
    );

    const handleFileSelect = (files: File[]) => {
        if (!files.length) return;

        const newUploads = Array.from(files).map((file) => {
            const newUpload: FileUploadState = {
                file,
                description: '',
                status: UploadStatus.PENDING,
                progress: 0,
                uploadedBytes: 0,
                totalBytes: file.size,
                secondsRemaining: null,
                uploadStartTime: null,
                uploadUrl: null,
                storagePath: null,
                error: null,
                abortController: null,
            };
            return newUpload;
        });

        setFileUploads((prev) => [...prev, ...newUploads]);

        setFieldErrors((prev) => {
            const { datasets, ...rest } = prev;
            return rest;
        });
        setFormError(null);
    };

    const handleFileDescriptionChange = (index: number, description: string) => {
        setFieldErrors((prev) => {
            const { datasets, ...rest } = prev;
            return rest;
        });
        setFormError(null);
        updateUploadState(index, { description });
        debouncedSaveDatasetMetadata();
    };

    const handleRemoveFileUpload = (index: number) => {
        const upload = fileUploads[index];

        if (upload && upload.status === UploadStatus.UPLOADING && upload.abortController) {
            upload.abortController.abort();
        }

        setFileUploads((prev) => prev.filter((_, i) => i !== index));

        // Save metadata to reflect removed file
        // Use setTimeout to ensure state update completes first
        setTimeout(() => saveDatasetMetadata(), 100);
    };

    const cancelUpload = (index: number) => {
        const upload = fileUploads[index];

        if (upload && upload.abortController) {
            upload.abortController.abort();
        }
    };

    const retryUpload = async (index: number) => {
        updateUploadState(index, {
            status: UploadStatus.PENDING,
            progress: 0,
            uploadedBytes: 0,
            error: null,
            abortController: null,
            uploadStartTime: null,
            uploadUrl: null,
        });

        await startUpload(index);
    };

    const updateSettings = <K extends keyof Settings>(key: K, value: Settings[K]) => {
        setFieldErrors((prev) => {
            const { [key]: _, ...rest } = prev;
            return rest;
        });
        setSettings((prev) => ({ ...prev, [key]: value }));
        setFormError(null);
    };

    const saveMetadata = useCallback(async () => {
        const saveStartTime = Date.now();
        setIsSaving(true);

        try {
            // Use refs to get latest state
            const currentSettings = settingsRef.current;
            const datasets = getCombinedDatasets();

            const metadata = {
                // Descriptive metadata
                name: currentSettings.name.trim(),
                description: currentSettings.datasetsDescription.trim(),
                domain: currentSettings.domain.trim(),
                intent: currentSettings.intent.trim(),
                datasets,
                datalib_dirs: getSelectedDatalibDirs(),
                global_datalib_dirs: getSelectedGlobalDatalibDirs(),
                // Job configuration parameters
                n_experiments: currentSettings.nExperiments,
                exploration_weight: currentSettings.explorationWeight,
                mcts_selection: currentSettings.mctsSelection,
                surprisal_width: currentSettings.surprisalWidth,
                evidence_weight: currentSettings.evidenceWeight,
                n_warmstart: currentSettings.nWarmstart,
                // Lineage
                lineage: {
                    parent_run_id: currentSettings.parentRunId ?? null,
                    parent_run_name: currentSettings.parentRunName ?? null,
                },
            };

            await api.saveMetadata(runid, metadata);
        } finally {
            // Ensure indicator shows for at least 1000ms
            const elapsed = Date.now() - saveStartTime;
            const remainingTime = Math.max(0, 1000 - elapsed);

            if (savingTimeoutRef.current) {
                clearTimeout(savingTimeoutRef.current);
            }

            savingTimeoutRef.current = setTimeout(() => {
                setIsSaving(false);
            }, remainingTime);
        }
    }, [api, runid]);

    // Create debounced versions of save functions
    const debouncedSaveMetadata = useMemo(
        () => debounce(() => saveMetadata(), debounceSaveMs),
        [saveMetadata, debounceSaveMs]
    );

    const debouncedSaveDatasetMetadata = useMemo(
        () => debounce(() => saveDatasetMetadata(), debounceSaveMs),
        [saveDatasetMetadata, debounceSaveMs]
    );

    // Cleanup debounced functions and saving timeout on unmount
    useEffect(() => {
        return () => {
            debouncedSaveMetadata.cancel();
            debouncedSaveDatasetMetadata.cancel();
            if (savingTimeoutRef.current) {
                clearTimeout(savingTimeoutRef.current);
            }
        };
    }, [debouncedSaveMetadata, debouncedSaveDatasetMetadata]);

    const handleExperimentsChange = (value: string) => {
        if (value === '') {
            setFieldErrors((prev) => ({
                ...prev,
                nExperiments: 'Number of experiments is required',
            }));
            setSettings((prev) => ({ ...prev, nExperiments: '' as any }));
            return;
        }

        const num = parseInt(value, 10);

        if (isNaN(num) || num < 1 || num > maxExperiments) {
            setFieldErrors((prev) => ({
                ...prev,
                nExperiments: budgetError,
            }));
        } else {
            updateSettings('nExperiments', num);
            debouncedSaveMetadata();
            setFormError(null);
        }
    };

    const isFormInvalid = () => {
        const errors: FieldErrors = {};

        // Check Files/Preloaded
        const hasNoFiles = fileUploads.length === 0;
        const hasNoPreloaded = selectedIds.size === 0;
        const hasNoDatalib = selectedDatalibDirs.size === 0 && selectedGlobalDatalibDirs.size === 0;

        if (hasNoFiles && hasNoPreloaded && hasNoDatalib) {
            const alternatives = [
                hasAi1Permission ? 'a preloaded dataset' : null,
                availableDatalibDirs.length > 0 ? 'a data library directory' : null,
            ].filter(Boolean);
            errors.datasets = alternatives.length
                ? `Please upload at least one file or select ${alternatives.join(' or ')}`
                : 'Please upload at least one file';
        }

        // Check Name & Description
        if (!settings.name.trim()) {
            errors.name = 'Run name is required';
        }

        if (!settings.datasetsDescription.trim()) {
            errors.datasetsDescription = 'Description for datasets is required';
        }

        // Check Experiment Budget
        if (
            !settings.nExperiments ||
            settings.nExperiments < 1 ||
            settings.nExperiments > maxExperiments
        ) {
            errors.nExperiments = budgetError;
        }

        // Check the object keys directly
        const hasErrors = Object.keys(errors).length > 0;

        if (hasErrors) {
            setFieldErrors(errors);
        } else {
            setFieldErrors({});
        }

        return hasErrors;
    };

    const handleSubmit = async () => {
        setIsSubmitting(true);

        // Flush any pending debounced saves
        debouncedSaveMetadata.flush();
        debouncedSaveDatasetMetadata.flush();

        if (isFormInvalid()) {
            addErrorToast('Please complete the highlighted required fields.');
            setIsSubmitting(false);
            return;
        }

        try {
            // Check if all uploads are complete
            const pendingUploads = fileUploads.filter(
                (u) => u.status === UploadStatus.UPLOADING || u.status === UploadStatus.PENDING
            );

            if (pendingUploads.length > 0) {
                addErrorToast(
                    `Please wait for ${pendingUploads.length} ${pendingUploads.length === 1 ? 'file' : 'files'} to finish uploading.`
                );
                setIsSubmitting(false);
                return;
            }

            const failedUploads = fileUploads.filter((u) => u.status === UploadStatus.ERROR);
            if (failedUploads.length > 0) {
                setFormError('Some uploads failed. Please remove failed files or retry them.');
                setIsSubmitting(false);
                return;
            }

            // Save metadata (includes all job configuration)
            await saveMetadata();

            // Submit run - backend reads configuration from metadata
            const response = await api.submitRun(runid);

            // Update run in context with new details so it moves from Drafts to Sessions
            updateViewerRun({
                id: runid,
                name: settings.name.trim(),
                details: getRunDetailsFromApi(response.data.run_details),
            });

            // Notify parent of success
            onSubmitSuccess();
        } catch (err) {
            console.error('Error submitting run:', err);
            setFormError(err instanceof Error ? err.message : 'Failed to submit run');
        } finally {
            setIsSubmitting(false);
        }
    };

    const togglePreloadedDataset = (id: string) => {
        setSelectedIds((prev) => {
            const next = new Set(prev);
            if (next.has(id)) next.delete(id);
            else next.add(id);
            return next;
        });
        debouncedSaveMetadata(); // Auto-save when selection changes
    };

    const toggleDatalibDir = (scope: DatalibScope, name: string) => {
        const setSelected =
            scope === 'global' ? setSelectedGlobalDatalibDirs : setSelectedDatalibDirs;
        setSelected((prev) => {
            const next = new Set(prev);
            if (next.has(name)) next.delete(name);
            else next.add(name);
            return next;
        });
        setFieldErrors((prev) => {
            const { datasets, ...rest } = prev;
            return rest;
        });
        setFormError(null);
        debouncedSaveMetadata(); // Auto-save when selection changes
    };

    const updatePreloadedDescription = (id: string, desc: string) => {
        setPreloadedDescs((prev) => ({ ...prev, [id]: desc }));
        debouncedSaveMetadata(); // Auto-save when description changes
    };

    return {
        // Computed values
        creditsAvailable,
        creditsEnabled,
        creditsAfterRun:
            creditsAvailable -
            creditsForExperiments(Number(settings.nExperiments) || 0, experimentsPerCredit),
        experimentsPerCredit,
        freeExperiments: freeExperimentsPerRun(experimentsPerCredit),
        outOfCredits,
        creditsAccountError,
        moreCreditsUrl: credits?.more_credits_url ?? null,

        // Dataset upload state
        fileUploads,
        maxFileSize,

        // Run configuration state
        settings,
        fieldErrors,

        // Submission state
        isSubmitting,
        formError,

        // Loading state
        isLoading,

        // Saving state
        isSaving,

        // Setters
        updateSettings,
        saveMetadata,

        // Debounced save functions
        debouncedSaveMetadata,
        debouncedSaveDatasetMetadata,

        // Handlers
        handleFileSelect,
        handleFileDescriptionChange,
        handleRemoveFileUpload,
        cancelUpload,
        retryUpload,
        handleExperimentsChange,
        handleSubmit,
        hasAi1Permission,
        selectedPreloadedDatasets,
        selectedDatasetIds: selectedIds,
        togglePreloadedDataset,
        updatePreloadedDescription,
        availableDatalibDirs,
        selectedDatalibDirs,
        selectedGlobalDatalibDirs,
        toggleDatalibDir,
    };
}
