import os
import platform
import re

class Ash:
    def __init__(self):
        self.command_prefix = "ash "
        self.commands=[]
        self.input_text_pos=[]
        self.command_is_pipe=False

    def process_command(self, command):
        """
        Processes the input text to extract the Ash command and tags.
        """
    
        self.command_is_pipe=False
        len_input_text=0
        self.input_text_pos=[]
        # If the command contains a pipe, extract the part before the pipe
        if "|" in command:
            self.command_is_pipe=True
            self.commands = command.split(" | ")
            for i in range(len(self.commands)):
                len_input_text+=1
                if self.commands[i].startswith(self.command_prefix):
                    self.input_text_pos.append(i)
                             
        if self.command_is_pipe==False:
            self.commands = [command]
            self.input_text_pos.append(0)
            len_input_text=1
            
        return self.input_text_pos
        
    def extract_tags(self, index):     
        # Extract the command text from the input text at the specified index
        command_text = self.commands[index][len(self.command_prefix):].strip()
        self.commands[index]=command_text

        # Extract tags and their arguments from the command (e.g., '-h', '--help', '--file example.txt')
        tagsWithArguments = re.findall(r"--?\w+\s+[^-]+", command_text)  # Matches tags with arguments
        for tagsWithArgument in tagsWithArguments:
            command_text = command_text.replace(tagsWithArgument, "")
            
        tags = re.findall(r"--?\w+", command_text)  # Matches tags like -h or --help
        
        #Arrange tags in order, tags with "--" come first, then tags with "-"
        tags = sorted(tags, key=len, reverse=True)  # Sort by length
        
        for tag in tags:
            command_text = command_text.replace(tag, "")
        # Clean up the command_text by stripping extra spaces
        command_text = command_text.strip()
        
        return (command_text, tags, tagsWithArguments)
        
    def combine_commands(self):
        command = self.commands[0]
        if self.command_is_pipe==True:
            for i in range(1,len(self.commands)):
                command = command + " | " + self.commands[i]
        return command

    def generate_shell_command(self, text, tags, tagsWithArguments, index=0):
        """
        Generates a shell command based on the input text.
        Known phrases are mapped directly; anything else is translated by the
        local AI (the model AshCode uses, served by colibri).
        """
        if text.startswith("list files"):
            self.commands[index] = "dir" if os.name == "nt" else "ls"
            return self.commands[index]
        request = " ".join([text] + tags + [t.strip() for t in tagsWithArguments]).strip()
        command = self.ai_translate(request)
        if not command:
            command = f"echo Couldnt generate a command for: {text}"
        self.commands[index] = command
        return command

    def ai_translate(self, request):
        """Ask the local model for one shell command. Returns None when no model answers."""
        try:
            from ashcode.config import load_config
            from ashcode.llm import ChatClient, LLMError
            from ashcode.tools.shell import pick_shell
        except ImportError:
            return None
        config = load_config()
        client = ChatClient(config["base_url"], config.get("api_key", "local"), config.get("model", ""),
                            timeout=600)
        shell, _ = pick_shell(config.get("shell", "auto"))
        system_os = {"nt": "Windows"}.get(os.name, platform.system())
        messages = [
            {"role": "system", "content": (
                f"You translate requests into a single {shell} command for {system_os}. "
                "Reply with the command only: no explanation, no code fences. "
                "Prefer safe, read-only commands when the request allows it.")},
            {"role": "user", "content": request},
        ]
        try:
            answer = client.complete_text(messages, options={"temperature": 0.1, "max_tokens": 200,
                                                             "enable_thinking": False})
        except (LLMError, Exception):
            return None
        answer = re.sub(r"<think>.*?</think>", "", answer, flags=re.S).strip()
        answer = re.sub(r"^```\w*\s*|\s*```$", "", answer).strip()
        return answer.splitlines()[0].strip() if answer else None
    def get_command(self, command):
        n_ashCommands=self.process_command(command)
        for i in n_ashCommands:
            commandText, tags, tagsWithArguments = self.extract_tags(i)
            self.generate_shell_command(commandText, tags, tagsWithArguments, i)
        resultCommand = self.combine_commands()
        return resultCommand

# Example usage
if __name__ == "__main__":
    ash = Ash()
    input_text = "ash list files | grep .py"
    print(f"Shell Command: {ash.get_command(input_text)}")