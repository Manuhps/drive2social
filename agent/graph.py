from typing import Optional, TypedDict


# Definir a tipagem do Estado do Agente (AgentState)
# Este estado viaja por todos os nós do grafo, isolando os dados de cada cliente
class AgentState(TypedDict):
    client_name: Optional[str]
    drive_folder_id: Optional[str]
    video_path: Optional[str]
    video_file_id: Optional[str]
    original_filename: Optional[str]
    final_description: Optional[str]
    # Mensagem de erro do nó que falhou; se estiver preenchida, o vídeo não é dado como processado
    error: Optional[str]
    # Contexto opcional do cliente (config/clients.json) acrescentado ao prompt do Gemini
    prompt_context: Optional[str]
